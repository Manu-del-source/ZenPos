from django.db import transaction
from django.db.models import Q
from django.http import StreamingHttpResponse
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, PermissionDenied, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from modules.accounts.models import Employee
from modules.accounts.stations import allows_till, station
from modules.core.audit import record_audit, snapshot
from modules.core.mixins import BranchScopedMixin

from .closeout import (
    annotate_movements,
    csv_rows,
    day_bounds,
    organization_zone,
    report_summary,
    session_row,
)
from .models import Branch, CashSession, Till, ZReport
from .serializers import (
    BranchSerializer,
    CashSessionSerializer,
    CloseCashSessionSerializer,
    OpenCashSessionSerializer,
    RecordCashMovementSerializer,
    ReviewCashSessionSerializer,
    TillSerializer,
)
from .services import (
    close_cash_session,
    open_cash_session,
    reconciliation_for,
    record_cash_movement,
    review_cash_session,
)
from .zreports import (
    build_x_snapshot,
    business_date_for,
    finalize_z_report,
    report_payload,
    z_csv_rows,
)


class BranchViewSet(BranchScopedMixin, viewsets.ModelViewSet):
    """Branches in the caller's organization.

    A user posted to specific branches sees only those. A user with no postings
    is organization-wide (head office) and sees them all. That is the *where*
    half of authorization, enforced here on the queryset rather than by the
    client filtering a full list.
    """

    queryset = Branch.objects.select_related("organization", "manager").all()
    serializer_class = BranchSerializer

    # The Branch *is* the branch, so scoping filters on its own key.
    branch_field = "id"

    # Opening a branch is not operating in one: the access rows for a branch that
    # does not exist yet cannot exist either, so this relies on branches.manage.
    enforce_branch_access_on_create = False

    required_permissions = ("branches.view",)
    required_permissions_by_action = {
        "create": ("branches.manage",),
        "update": ("branches.manage",),
        "partial_update": ("branches.manage",),
        "destroy": ("branches.manage",),
    }

    def perform_create(self, serializer):
        # A new branch is a structural change to the tenant; audit it. The
        # super call matters: it is what stamps the caller's organization on
        # the new branch (OrganizationScopedMixin.perform_create).
        with transaction.atomic():
            # Creating a new branch requires an organization-wide grant; a
            # branch-scoped branches.manage grant cannot authorize new scope.
            self.assert_branch_permissions(None)
            super().perform_create(serializer)
            record_audit(
                action="branch.created",
                entity_type="branch",
                entity_id=serializer.instance.pk,
                actor=self.request.user,
                request=self.request,
                branch=serializer.instance,
                after=snapshot(serializer.instance),
            )

    def perform_update(self, serializer):
        # Covers the deactivation path (``PATCH {"is_active": false}``), which
        # is how a branch closes. ``branch`` records where it happened.
        with transaction.atomic():
            before = snapshot(serializer.instance)
            serializer.save()
            record_audit(
                action="branch.updated",
                entity_type="branch",
                entity_id=serializer.instance.pk,
                actor=self.request.user,
                request=self.request,
                branch=serializer.instance,
                before=before,
                after=snapshot(serializer.instance),
            )

    def destroy(self, request, *args, **kwargs):
        """Let platform super admins remove a branch from operation safely.

        Branches own historical stock, till, cash-session and sales records, so
        even platform administrators must not hard-delete the row. For platform
        support, DELETE is an audited deactivation across any organization.
        Business-level users must use the normal branch-management flow.
        """
        if not getattr(request.user, "is_superuser", False):
            raise MethodNotAllowed(
                "DELETE",
                detail=(
                    "Only a ZenPOS super admin can remove a branch. "
                    "Business users can deactivate branches."
                ),
            )

        branch = self.get_object()
        with transaction.atomic():
            before = snapshot(branch)
            if branch.is_active:
                branch.is_active = False
                branch.save(update_fields=["is_active", "updated_at"])
            record_audit(
                action="branch.deactivated_by_platform",
                entity_type="branch",
                entity_id=branch.pk,
                actor=request.user,
                request=request,
                branch=branch,
                before=before,
                after=snapshot(branch),
            )
        return Response(status=204)


class TillViewSet(BranchScopedMixin, viewsets.ModelViewSet):
    """Tills in the caller's branches.

    Manual creation and deactivation are management acts (``tills.manage``); reading
    a till — including the open session it is running — needs only branch view
    access, because the cashier's POS must be able to name the register it is
    selling from. Deletion is refused: closed sessions and cash movements hang
    off a till, so a shop closes a till by deactivating it.
    """

    queryset = Till.objects.select_related("branch", "organization").all()
    serializer_class = TillSerializer

    def get_queryset(self):
        rows = super().get_queryset()
        employee = station(self.request.user)
        if employee:
            rows = rows.filter(branch_id=employee.branch_id)
            if employee.assigned_till_id:
                rows = rows.filter(pk=employee.assigned_till_id)
        return rows

    branch_field = "branch"

    required_permissions = ("branches.view",)
    required_permissions_by_action = {
        "start": ("branches.view", "cash.open"),
        "create": ("tills.manage",),
        "update": ("tills.manage",),
        "partial_update": ("tills.manage",),
        "destroy": ("tills.manage",),
    }

    @action(detail=False, methods=["post"])
    @transaction.atomic
    def start(self, request):
        """Start selling without granting the cashier general till management."""
        user = request.user
        branch_id = serializers.UUIDField().run_validation(request.data.get("branch"))
        self.assert_branch_access(branch_id)
        self.assert_branch_permissions(branch_id)
        Employee.objects.select_for_update().filter(user_id=user.pk).first()
        employee = station(user)
        if employee and employee.branch_id != branch_id:
            raise PermissionDenied("Use your assigned branch.")
        branches = Branch.objects.filter(is_active=True)
        if not user.is_superuser:
            branches = branches.filter(organization_id=user.organization_id)
        branch = get_object_or_404(branches, pk=branch_id)
        tills = self.get_queryset().filter(branch=branch, organization_id=branch.organization_id)
        existing = CashSession.objects.filter(opened_by=user, status=CashSession.Status.OPEN)
        if employee and existing.exclude(branch=branch).exists():
            raise ValidationError("Close your existing shift first.")
        own = existing.filter(branch=branch).first()
        if own:
            till = get_object_or_404(tills, pk=own.till_id, is_active=True)
            return Response(self.get_serializer(till).data)

        active = tills.filter(is_active=True)
        occupied = CashSession.objects.filter(branch=branch, status=CashSession.Status.OPEN)
        free = active.exclude(pk__in=occupied.values("till_id"))
        till = free.first()
        if not till:
            if employee and employee.assigned_till_id:
                raise ValidationError("Your assigned till is unavailable.")
            # Serialize first-use provisioning. Never reactivate a disabled register.
            branch = get_object_or_404(branches.select_for_update(), pk=branch_id)
            if existing.filter(branch=branch).exists() or free.exists():
                raise ValidationError("Till availability changed. Refresh and try again.")
            if tills.exists() and not active.exists():
                raise ValidationError("All tills are disabled. Enable a till in branch settings.")
            names = set(tills.values_list("name", flat=True))
            number = 1
            while f"Till {number:02d}" in names:
                number += 1
            till = Till.objects.create(
                organization_id=branch.organization_id, branch=branch, name=f"Till {number:02d}"
            )
            record_audit(
                action="till.created", entity_type="till", entity_id=till.pk,
                actor=user, request=request, branch=branch, after=snapshot(till),
            )
        open_cash_session(till=till, actor=user, opening_cash=None, request=request)
        return Response(self.get_serializer(till).data, status=201)

    def perform_create(self, serializer):
        with transaction.atomic():
            super().perform_create(serializer)
            record_audit(
                action="till.created",
                entity_type="till",
                entity_id=serializer.instance.pk,
                actor=self.request.user,
                request=self.request,
                branch=serializer.instance.branch,
                after=snapshot(serializer.instance),
            )

    def perform_update(self, serializer):
        with transaction.atomic():
            before = snapshot(serializer.instance)
            serializer.save()
            record_audit(
                action="till.updated",
                entity_type="till",
                entity_id=serializer.instance.pk,
                actor=self.request.user,
                request=self.request,
                branch=serializer.instance.branch,
                before=before,
                after=snapshot(serializer.instance),
            )

    def destroy(self, request, *args, **kwargs):
        raise MethodNotAllowed("DELETE", detail="Tills are deactivated, not deleted.")


class CashSessionViewSet(
    BranchScopedMixin,
    viewsets.GenericViewSet,
    viewsets.mixins.ListModelMixin,
    viewsets.mixins.RetrieveModelMixin,
):
    """Cash sessions: open, move, close, reconcile, review.

    Reads (list, retrieve, reconciliation, review) are supervisory and need
    ``cash.review``; the list is branch-scoped like every other read in the
    project. The cashiers themselves meet the drawer through the till: opening
    a session and closing their own need ``cash.open`` / ``cash.close``, and
    manual cash movements need ``cash.adjust``, which cashiers do not hold by
    default — money leaving the drawer for reasons other than a sale or refund
    is a supervised act.

    Every write asserts branch access to the session's branch, so a supervisor
    posted to Westlands cannot close Karen's drawer even though both sessions
    exist in the same organization.
    """

    queryset = CashSession.objects.select_related(
        "till", "branch", "organization", "opened_by", "closed_by", "reviewed_by"
    ).all()
    serializer_class = CashSessionSerializer

    def get_queryset(self):
        rows = super().get_queryset()
        employee = station(self.request.user)
        if employee:
            rows = rows.filter(branch_id=employee.branch_id, opened_by=self.request.user)
            if employee.assigned_till_id:
                rows = rows.filter(till_id=employee.assigned_till_id)
        return rows

    branch_field = "branch"

    required_permissions = ("cash.review",)
    required_permissions_by_action = {
        "open": ("cash.open",),
        "close": ("cash.close",),
        "close_check": ("cash.close",),
        "movements": ("cash.adjust",),
        "reconciliation": ("cash.review",),
        "review": ("cash.review",),
        "daily_closeout": ("cash.review",),
        "x_report": ("cash.review",),
        "z_report": ("cash.review",),
        "own_closeout": ("cash.close",),
    }

    @action(detail=False, methods=["post"], url_path="open")
    @transaction.atomic
    def open(self, request):
        """Open a session at the named till with the declared float."""
        serializer = OpenCashSessionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        till = serializer.validated_data["till"]
        # Lock the employee before the till so one cashier cannot open two
        # different drawers concurrently or change assignment mid-open.
        Employee.objects.select_for_update().filter(user_id=request.user.pk).first()
        employee = station(request.user)
        if employee:
            if not allows_till(employee, till):
                raise PermissionDenied("Choose an allowed till at your assigned branch.")
            if CashSession.objects.filter(
                opened_by=request.user, status=CashSession.Status.OPEN
            ).exists():
                raise ValidationError("Close your current shift before opening another till.")
        # The till comes from the payload, not an org-scoped queryset, so the
        # tenant check is explicit: a user with no branch postings is
        # organization-wide *within their own organization* — never across it.
        user = self.request.user
        if not getattr(user, "is_superuser", False) and (
            getattr(user, "organization_id", None) != till.organization_id
        ):
            raise PermissionDenied("You do not have access to that till.")
        # Till access is branch access: posting determines where one may work
        # a register.
        self.assert_branch_access(till.branch_id)
        session = open_cash_session(
            till=till,
            actor=request.user,
            opening_cash=serializer.validated_data.get("opening_cash"),
            request=request,
        )
        return Response(CashSessionSerializer(session).data, status=201)

    def _session(self, pk):
        return self.get_object()

    def _assert_session_branch_access(self, session):
        self.assert_branch_access(session.branch_id)

    @action(detail=True, methods=["get"], url_path="close-check")
    def close_check(self, request, pk=None):
        """Warn about unpaid sales without revealing the expected drawer amount."""
        from modules.sales.models import Sale
        from modules.sales.settlement import fully_paid_sales

        session = self._session(pk)
        self._assert_session_branch_access(session)
        if session.opened_by_id != request.user.pk:
            raise PermissionDenied("Check only your own till.")
        if session.status != CashSession.Status.OPEN:
            raise ValidationError({"detail": "Till already closed. Refresh the register."})
        sales = Sale.objects.filter(
            organization=session.organization, cash_session=session, status=Sale.Status.COMPLETED
        )
        unpaid = sales.exclude(pk__in=fully_paid_sales(sales).values("pk"))
        response = Response({"unsettled": unpaid.count()})
        response["Cache-Control"] = "no-store"
        return response

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """Close with the physical count; the server computes expected and variance."""
        session = self._session(pk)
        self._assert_session_branch_access(session)
        serializer = CloseCashSessionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if (
            serializer.validated_data["card_total"]
            and session.opened_by_id != request.user.pk
        ):
            raise PermissionDenied("Only the shift owner can declare card payments.")
        session = close_cash_session(
            session=session,
            actor=request.user,
            counted_cash=serializer.validated_data["counted_cash"],
            held_here=serializer.validated_data.get("held_here"),
            excludes_float=serializer.validated_data["excludes_float"],
            card_total=serializer.validated_data["card_total"],
            notes=serializer.validated_data.get("notes", ""),
            request=request,
        )
        # Phones paired to this shift stop with it. Scanner requests also
        # re-check the OPEN shift on every call, so this explicit revoke is
        # the record of *why* they stopped, not the only barrier. Local
        # import: scanner sits above branches in the module order.
        from modules.scanner.services import revoke_for_cash_session

        revoke_for_cash_session(session, reason="shift_closed", request=request)
        return Response({
            **CashSessionSerializer(session).data,
            "card_total": str(serializer.validated_data["card_total"]),
        })

    @action(detail=True, methods=["post"], url_path="movements")
    def movements(self, request, pk=None):
        """Record a manual cash movement (in, out or drop) on an open session."""
        session = self._session(pk)
        self._assert_session_branch_access(session)
        serializer = RecordCashMovementSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        movement = record_cash_movement(
            session=session,
            movement_type=data["movement_type"],
            amount=data["amount"],
            reason=data["reason"],
            actor=request.user,
            source=data["source"],
            reference=data.get("reference", ""),
            request=request,
        )
        return Response(
            {
                "id": str(movement.pk),
                "session": str(movement.session_id),
                "movement_type": movement.movement_type,
                "source": movement.source,
                "amount": str(movement.amount),
                "reason": movement.reason,
                "reference": movement.reference,
                "created_by": movement.created_by.get_username(),
                "created_at": movement.created_at,
            },
            status=201,
        )

    @action(detail=True, methods=["get"], url_path="reconciliation")
    def reconciliation(self, request, pk=None):
        """The full drawer story: float, movements by kind, expected, count, variance."""
        return Response(reconciliation_for(self._session(pk)))

    @staticmethod
    def _closeout_csv(sessions, filename):
        response = StreamingHttpResponse(csv_rows(sessions), content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        return response

    @action(detail=False, methods=["get"], url_path="daily-closeout")
    def daily_closeout(self, request):
        """A branch's closed shifts on its organization's local business day."""
        organization = self.get_organization()
        if organization is None:
            raise PermissionDenied("An organization is required.")
        branch_id = serializers.UUIDField().run_validation(request.query_params.get("branch"))
        day = serializers.DateField().run_validation(request.query_params.get("date"))
        branch = get_object_or_404(Branch, pk=branch_id, organization=organization)
        self.assert_branch_access(branch.pk)
        self.assert_branch_permissions(branch.pk)
        zone = organization_zone(organization)
        start, end = day_bounds(day, zone)
        sessions = annotate_movements(
            self.get_queryset().filter(
                branch=branch,
                status=CashSession.Status.CLOSED,
                closed_at__gte=start,
                closed_at__lt=end,
            )
        ).order_by("closed_at", "pk")
        if request.query_params.get("download") == "csv":
            return self._closeout_csv(sessions, f"zenpos-closeout-{day.isoformat()}.csv")
        summary = report_summary(sessions)
        page = self.paginate_queryset(sessions)
        response = self.get_paginated_response([session_row(session) for session in page])
        response.data.update(
            date=day.isoformat(),
            timezone=organization.timezone,
            branch=branch.name,
            currency=organization.currency,
            totals=summary,
            incomplete_sessions=sessions.filter(
                Q(expected_cash__isnull=True)
                | Q(counted_cash__isnull=True)
                | Q(cash_variance__isnull=True)
            ).count(),
        )
        return response

    def _report_scope(self, request, payload=None):
        data = request.query_params if payload is None else payload
        organization = self.get_organization()
        if organization is None:
            raise PermissionDenied("An organization is required.")
        branch_id = serializers.UUIDField().run_validation(data.get("branch"))
        day = serializers.DateField().run_validation(data.get("date"))
        branch = get_object_or_404(
            Branch.objects.select_related("organization"),
            pk=branch_id,
            organization=organization,
        )
        self.assert_branch_access(branch.pk)
        self.assert_branch_permissions(branch.pk)
        current_day = business_date_for(branch)
        if day > current_day:
            raise ValidationError({"date": "A report cannot be run for a future business date."})
        return branch, day

    @action(detail=False, methods=["get"], url_path="x-report")
    def x_report(self, request):
        """Live, non-final X preview for a branch and local business date."""
        branch, day = self._report_scope(request)
        if ZReport.objects.filter(branch=branch, business_date=day).exists():
            raise ValidationError({"detail": "This business date is finalized; use the Z report."})
        return Response(build_x_snapshot(branch, day))

    @action(detail=False, methods=["get", "post"], url_path="z-report")
    def z_report(self, request):
        """Read the immutable Z snapshot or finalize today's branch report once."""
        if request.method == "POST":
            branch, day = self._report_scope(request, request.data)
            report = finalize_z_report(
                branch=branch,
                business_date=day,
                actor=request.user,
                request=request,
            )
            return Response(report_payload(report), status=201)

        branch, day = self._report_scope(request)
        report = get_object_or_404(
            ZReport.objects.select_related("finalized_by"), branch=branch, business_date=day
        )
        payload = report_payload(report)
        if request.query_params.get("download") == "csv":
            response = StreamingHttpResponse(z_csv_rows(report.snapshot), content_type="text/csv")
            response["Content-Disposition"] = (
                f'attachment; filename="zenpos-z-report-{branch.code}-{day.isoformat()}.csv"'
            )
            response["Cache-Control"] = "private, no-store"
            return response
        return Response(payload)

    @action(detail=True, methods=["get"], url_path="own-closeout")
    def own_closeout(self, request, pk=None):
        """Cashiers can export their own closed shifts, not coworkers' shifts."""
        sessions = self.get_queryset().filter(
            opened_by=request.user, status=CashSession.Status.CLOSED
        )
        session = get_object_or_404(sessions, pk=pk)
        if session.closed_at is None:
            raise ValidationError({"detail": "This shift has no closing timestamp."})
        organization_zone(session.organization)
        return self._closeout_csv(
            annotate_movements(sessions.filter(pk=session.pk)), f"zenpos-shift-{session.pk}.csv"
        )

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        """A supervisor's annotation on a closed session's discrepancy."""
        session = self._session(pk)
        self._assert_session_branch_access(session)
        serializer = ReviewCashSessionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session = review_cash_session(
            session=session,
            actor=request.user,
            notes=serializer.validated_data["notes"],
            request=request,
        )
        return Response(CashSessionSerializer(session).data)
