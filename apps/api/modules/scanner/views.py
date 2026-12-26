"""Scanner API views.

Two trust zones, kept apart deliberately:

* Cashier-terminal views use the normal JWT + ``HasPermission`` layer and
  are scoped to sessions/pairings the caller owns at the named till/shift.
* Phone views use ``ScannerTokenAuthentication`` + ``IsScannerSession`` and
  can only read/write rows inside their own binding.

URLs are mounted under ``/api/v2/scanner/…`` (see urls.py).
"""

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from modules.accounts.models import Employee
from modules.accounts.permissions import user_has_permission_at_branch
from modules.branches.models import Branch, CashSession, Till
from modules.catalog.models import Product
from modules.core.audit import record_audit

from .authentication import IsScannerSession, ScannerTokenAuthentication
from .models import ScannerEvent, ScannerMode, ScannerPairing, ScannerSession
from .serializers import (
    EventAckSerializer,
    InventoryEventQuerySerializer,
    InventoryPairingCreateSerializer,
    PairingClaimSerializer,
    PairingCreateSerializer,
    ScanCreateSerializer,
    event_payload,
    session_payload,
)
from .services import (
    EVENT_TTL,
    INVENTORY_EVENT_TTL,
    MODE_ANY_PERMISSIONS,
    MODE_OUTCOMES,
    claim_pairing,
    create_inventory_pairing,
    create_pairing,
    expire_event,
    expire_stale_inventory_pending,
    expire_stale_pending,
    revoke_pairing,
    revoke_session,
    scanner_session_is_usable,
    validate_barcode,
)


def _can_manage_binding(user, binding) -> bool:
    if getattr(user, "is_superuser", False):
        return True
    if binding.mode == ScannerMode.CHECKOUT:
        return user_has_permission_at_branch(user, "sales.create", binding.branch_id)
    return any(
        user_has_permission_at_branch(user, code, binding.branch_id)
        for code in MODE_ANY_PERMISSIONS.get(binding.mode, ())
    )


class PairingCreateView(APIView):
    """Mint a pairing token for the caller's open shift at one till."""

    required_permissions = ("sales.create",)
    throttle_scope = "scanner_pairing"
    throttle_classes = [ScopedRateThrottle]

    def post(self, request):
        serializer = PairingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = request.user
        organization = getattr(user, "organization", None)
        branch_qs = Branch.objects.all()
        till_qs = Till.objects.all()
        session_qs = CashSession.objects.all()
        if not getattr(user, "is_superuser", False):
            if organization is None:
                raise PermissionDenied("A cashier account with an organization is required.")
            branch_qs = branch_qs.filter(organization=organization)
            till_qs = till_qs.filter(organization=organization)
            session_qs = session_qs.filter(organization=organization)
        branch = get_object_or_404(branch_qs, pk=data["branch"])
        till = get_object_or_404(till_qs, pk=data["till"])
        cash_session = get_object_or_404(session_qs, pk=data["cash_session"])
        pairing, raw_token = create_pairing(
            cashier=user,
            branch=branch,
            till=till,
            cash_session=cash_session,
            request=request,
        )
        return Response(
            {
                "id": str(pairing.pk),
                "pairing_token": raw_token,
                # Relative on purpose: the cashier builds the absolute URL
                # from the origin they are actually using (LAN, Tailscale or
                # public HTTPS), so FRONTEND_URL need not be phone-reachable.
                "pairing_path": f"/scanner?pair={raw_token}",
                "expires_at": pairing.expires_at.isoformat(),
                "branch": str(branch.pk),
                "till": str(till.pk),
                "till_name": till.name,
                "cash_session": str(cash_session.pk),
            },
            status=status.HTTP_201_CREATED,
        )


class InventoryPairingCreateView(APIView):
    """Mint a phone pairing for an inventory employee and operation.

    The service performs the mode-specific branch permission check; declaring a
    single static permission here would incorrectly require every inventory
    capability from every role.
    """

    required_permissions = ()
    throttle_scope = "scanner_pairing"
    throttle_classes = [ScopedRateThrottle]

    def post(self, request):
        serializer = InventoryPairingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = request.user
        employee_qs = Employee.objects.select_related("user", "branch", "organization")
        branch_qs = Branch.objects.all()
        if not getattr(user, "is_superuser", False):
            employee_qs = employee_qs.filter(organization=getattr(user, "organization", None))
            branch_qs = branch_qs.filter(organization=getattr(user, "organization", None))
        employee = get_object_or_404(employee_qs, pk=data["employee"])
        branch = get_object_or_404(branch_qs, pk=data["branch"])
        if employee.user_id != user.pk and not getattr(user, "is_superuser", False):
            raise PermissionDenied(
                "An inventory scanner must be paired to your own employee record."
            )
        pairing, raw_token = create_inventory_pairing(
            employee=employee,
            branch=branch,
            mode=data["mode"],
            operation=data["operation"],
            request=request,
        )
        return Response(
            {
                "id": str(pairing.pk),
                "pairing_token": raw_token,
                "pairing_path": f"/scanner?pair={raw_token}",
                "expires_at": pairing.expires_at.isoformat(),
                "branch": str(branch.pk),
                "employee": str(employee.pk),
                "mode": pairing.mode,
                "operation": pairing.operation,
                "till": None,
                "cash_session": None,
            },
            status=status.HTTP_201_CREATED,
        )


class PairingClaimView(APIView):
    """Phone side: exchange a pairing token for a scanner session (once)."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "scanner_claim"
    throttle_classes = [ScopedRateThrottle]

    def post(self, request):
        serializer = PairingClaimSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session, raw_token = claim_pairing(
            raw_token=serializer.validated_data["pairing_token"],
            device_label=serializer.validated_data.get("device_label", ""),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            request=request,
        )
        payload = session_payload(session)
        payload["scanner_token"] = raw_token
        return Response(payload, status=status.HTTP_201_CREATED)


class PairingRevokeView(APIView):
    required_permissions = ()

    def post(self, request, pk):
        user = request.user
        queryset = ScannerPairing.objects.filter(cashier=user)
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        pairing = get_object_or_404(queryset.select_related("branch"), pk=pk)
        if not _can_manage_binding(user, pairing):
            raise PermissionDenied("You cannot revoke this scanner binding.")
        revoke_pairing(pairing, actor=user, request=request)
        return Response({"id": str(pairing.pk), "status": pairing.status})


class ScannerSessionListView(APIView):
    """The terminal's view of its bound phone session(s)."""

    required_permissions = ()

    def get(self, request):
        user = request.user
        queryset = (
            ScannerSession.objects.select_related("branch", "till", "cashier", "employee")
            .filter(cashier=user)
            .order_by("-created_at", "-id")
        )
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        till_id = request.query_params.get("till")
        cash_session_id = request.query_params.get("cash_session")
        if till_id:
            queryset = queryset.filter(till_id=till_id)
        if cash_session_id:
            queryset = queryset.filter(cash_session_id=cash_session_id)
        branch_id = request.query_params.get("branch")
        if branch_id:
            queryset = queryset.filter(branch_id=branch_id)
        mode = request.query_params.get("mode")
        if mode:
            queryset = queryset.filter(mode=mode)
        operation = request.query_params.get("operation")
        if operation:
            queryset = queryset.filter(operation=operation)
        employee_id = request.query_params.get("employee")
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)
        sessions = [session for session in queryset[:50] if _can_manage_binding(user, session)]
        return Response([session_payload(session) for session in sessions[:10]])


class ScannerSessionRevokeView(APIView):
    required_permissions = ()

    def delete(self, request, pk):
        return self._revoke(request, pk)

    def post(self, request, pk):
        return self._revoke(request, pk)

    def _revoke(self, request, pk):
        user = request.user
        queryset = ScannerSession.objects.filter(cashier=user)
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        session = get_object_or_404(queryset.select_related("branch"), pk=pk)
        if not _can_manage_binding(user, session):
            raise PermissionDenied("You cannot revoke this scanner binding.")
        revoke_session(session, reason="operator_disconnect", actor=user, request=request)
        return Response(session_payload(session))


class _ScannerPhoneView(APIView):
    authentication_classes = [ScannerTokenAuthentication]
    permission_classes = [IsScannerSession]
    throttle_scope = "scanner_poll"
    throttle_classes = [ScopedRateThrottle]


class ScannerSessionStatusView(_ScannerPhoneView):
    def get(self, request):
        return Response(session_payload(request.auth))


class ScannerHeartbeatView(_ScannerPhoneView):
    def post(self, request):
        now = timezone.now()
        ScannerSession.objects.filter(pk=request.auth.pk).update(last_seen_at=now)
        request.auth.last_seen_at = now
        return Response(session_payload(request.auth))


class ScannerDisconnectView(_ScannerPhoneView):
    throttle_scope = "scanner_scan"

    def post(self, request):
        session = request.auth
        revoke_session(session, reason="phone_disconnect", actor=session.cashier, request=request)
        return Response({"id": str(session.pk), "status": session.status})


class ScanCreateView(_ScannerPhoneView):
    """Phone submits one decoded barcode. Idempotent on client_event_id."""

    throttle_scope = "scanner_scan"

    def post(self, request):
        serializer = ScanCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        barcode, fmt = validate_barcode(data["barcode"], data.get("barcode_format", ""))
        session_id = request.auth.pk
        try:
            with transaction.atomic():
                # Serialize submissions from one phone. Besides making the
                # check-then-insert retry safe, this re-checks revocation and
                # the complete binding after waiting for the row lock. Only the
                # session is locked; its nullable relations are outer joins.
                session = (
                    ScannerSession.objects.select_for_update(of=("self",))
                    .select_related(
                        "cashier", "till", "branch", "cash_session", "organization", "employee"
                    )
                    .get(pk=session_id)
                )
                if not scanner_session_is_usable(session):
                    raise PermissionDenied("The phone scanner session is no longer active.")
                existing = ScannerEvent.objects.filter(
                    scanner_session=session, client_event_id=data["client_event_id"]
                ).first()
                if existing is not None:
                    if existing.barcode != barcode or existing.barcode_format != fmt:
                        raise ValidationError(
                            {
                                "detail": (
                                    "This scan event id was already used for a different barcode."
                                )
                            }
                        )
                    expire_event(existing)
                    return Response(
                        event_payload(existing, duplicate=True),
                        status=status.HTTP_200_OK,
                    )
                now = timezone.now()
                event = ScannerEvent.objects.create(
                    organization=session.organization,
                    branch=session.branch,
                    till=session.till,
                    cash_session=session.cash_session,
                    cashier=session.cashier,
                    employee=session.employee,
                    mode=session.mode,
                    operation=session.operation,
                    scanner_session=session,
                    client_event_id=data["client_event_id"],
                    barcode=barcode,
                    barcode_format=fmt,
                    expires_at=now
                    + (EVENT_TTL if session.mode == ScannerMode.CHECKOUT else INVENTORY_EVENT_TTL),
                )
                return Response(event_payload(event), status=status.HTTP_202_ACCEPTED)
        except IntegrityError as exc:
            # The database constraint is the final guard if another writer
            # did not use the same session lock. Translate only a real retry;
            # unrelated integrity failures remain visible to the server log.
            existing = ScannerEvent.objects.filter(
                scanner_session_id=session_id, client_event_id=data["client_event_id"]
            ).first()
            if existing is None:
                raise
            if existing.barcode != barcode or existing.barcode_format != fmt:
                raise ValidationError(
                    {"detail": "This scan event id was already used for a different barcode."}
                ) from exc
            return Response(event_payload(existing, duplicate=True), status=status.HTTP_200_OK)


class ScannerEventStatusView(_ScannerPhoneView):
    throttle_scope = "scanner_poll"

    def get(self, request, pk):
        event = get_object_or_404(ScannerEvent.objects.filter(scanner_session=request.auth), pk=pk)
        expire_event(event)
        return Response(event_payload(event))


class PendingEventsView(APIView):
    """Terminal polls here for scans waiting on its binding."""

    required_permissions = ("sales.create",)

    def get(self, request):
        user = request.user
        till_id = request.query_params.get("till")
        cash_session_id = request.query_params.get("cash_session")
        if not till_id or not cash_session_id:
            raise ValidationError({"detail": "till and cash_session are required."})
        active = ScannerSession.objects.filter(
            cashier=user,
            till_id=till_id,
            cash_session_id=cash_session_id,
            mode=ScannerMode.CHECKOUT,
            status=ScannerSession.Status.ACTIVE,
        )
        if not getattr(user, "is_superuser", False):
            active = active.filter(organization=getattr(user, "organization", None))
        if not active.exists():
            return Response([])
        expire_stale_pending(till_id=till_id, cash_session_id=cash_session_id, cashier_id=user.pk)
        events = (
            ScannerEvent.objects.filter(
                till_id=till_id,
                cash_session_id=cash_session_id,
                cashier=user,
                mode=ScannerMode.CHECKOUT,
                status=ScannerEvent.Status.PENDING,
                scanner_session__in=active,
            )
            .select_related("scanner_session")
            .order_by("created_at", "id")[:20]
        )
        return Response([event_payload(event) for event in events])


class InventoryPendingEventsView(APIView):
    """Poll scans for exactly one inventory employee/branch/operation."""

    required_permissions = ()

    def get(self, request):
        serializer = InventoryEventQuerySerializer(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = request.user
        active = ScannerSession.objects.filter(
            cashier=user,
            employee_id=data["employee"],
            branch_id=data["branch"],
            mode=data["mode"],
            operation=data["operation"],
            status=ScannerSession.Status.ACTIVE,
        )
        if not getattr(user, "is_superuser", False):
            active = active.filter(organization=getattr(user, "organization", None))
        active = [session for session in active if _can_manage_binding(user, session)]
        if not active:
            return Response([])
        expire_stale_inventory_pending(
            branch_id=data["branch"],
            cashier_id=user.pk,
            employee_id=data["employee"],
            mode=data["mode"],
            operation=data["operation"],
        )
        active_ids = [session.pk for session in active]
        events = (
            ScannerEvent.objects.filter(
                organization__in=[session.organization_id for session in active],
                branch_id=data["branch"],
                cashier=user,
                employee_id=data["employee"],
                mode=data["mode"],
                operation=data["operation"],
                status=ScannerEvent.Status.PENDING,
                scanner_session_id__in=active_ids,
            )
            .select_related("scanner_session", "product")
            .order_by("created_at", "id")[:50]
        )
        return Response([event_payload(event) for event in events])


class EventAckView(APIView):
    """Acknowledge one event only inside its original scanner binding."""

    required_permissions = ()

    @transaction.atomic
    def post(self, request, pk):
        serializer = EventAckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = request.user
        # Lock the event itself, not its nullable product/session/employee joins.
        queryset = ScannerEvent.objects.select_for_update(of=("self",)).select_related(
            "scanner_session", "product", "cash_session", "branch", "employee"
        )
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        event = get_object_or_404(queryset.filter(cashier=user), pk=pk)
        session = event.scanner_session

        # The event is a copy of the session binding. Checking both sides
        # prevents a copied/event-row mixup from crossing workflows.
        if (
            event.mode != session.mode
            or event.operation != session.operation
            or event.employee_id != session.employee_id
            or event.branch_id != session.branch_id
        ):
            return Response(
                {"detail": "The scan binding does not match its scanner session."},
                status=status.HTTP_409_CONFLICT,
            )
        if not _can_manage_binding(user, event) or not _can_manage_binding(user, session):
            raise PermissionDenied("You cannot acknowledge this scanner event.")
        if event.mode != ScannerMode.CHECKOUT and (
            data.get("mode") != event.mode or data.get("operation") != event.operation
        ):
            raise PermissionDenied("Mode and operation must match the inventory scan binding.")
        if data.get("mode") and data["mode"] != event.mode:
            raise PermissionDenied("The acknowledgement mode does not match the event.")
        if data.get("operation") and data["operation"] != event.operation:
            raise PermissionDenied("The acknowledgement operation does not match the event.")

        if event.status == ScannerEvent.Status.ACKED:
            # A retried ack returns the recorded outcome, never a second one.
            return Response(event_payload(event))
        now = timezone.now()
        if event.status == ScannerEvent.Status.EXPIRED or event.expires_at <= now:
            if event.status == ScannerEvent.Status.PENDING:
                event.status = ScannerEvent.Status.EXPIRED
                event.save(update_fields=["status", "updated_at"])
            return Response(
                {"detail": "This scan has expired and was not processed."},
                status=status.HTTP_410_GONE,
            )
        if not scanner_session_is_usable(session):
            return Response(
                {"detail": "The phone scanner session is no longer active."},
                status=status.HTTP_409_CONFLICT,
            )

        outcome = data["outcome"]
        if event.mode == ScannerMode.CHECKOUT:
            if outcome not in {
                ScannerEvent.Outcome.ADDED,
                ScannerEvent.Outcome.NOT_FOUND,
                ScannerEvent.Outcome.REJECTED,
            }:
                raise ValidationError({"outcome": "That outcome is not valid for checkout."})
            if event.cash_session is None or event.cash_session.status != CashSession.Status.OPEN:
                return Response(
                    {"detail": "The shift for this scan has closed."},
                    status=status.HTTP_409_CONFLICT,
                )
        else:
            if outcome not in MODE_OUTCOMES.get(event.mode, frozenset()):
                raise ValidationError(
                    {"outcome": "That outcome is not valid for this inventory mode."}
                )
            if event.till_id is not None or event.cash_session_id is not None:
                return Response(
                    {"detail": "Inventory events cannot be bound to a cashier shift."},
                    status=status.HTTP_409_CONFLICT,
                )

        product = None
        if outcome in {
            ScannerEvent.Outcome.ADDED,
            ScannerEvent.Outcome.REGISTERED,
            ScannerEvent.Outcome.RECEIVED,
            ScannerEvent.Outcome.COUNTED,
            ScannerEvent.Outcome.LOOKED_UP,
        }:
            product_id = data.get("product")
            if not product_id:
                raise ValidationError({"product": "A product is required for this outcome."})
            product = get_object_or_404(
                Product.objects.filter(
                    organization=event.organization, is_active=True, deleted_at__isnull=True
                ),
                pk=product_id,
            )
        event.status = ScannerEvent.Status.ACKED
        event.outcome = outcome
        event.outcome_reason = data.get("reason", "")
        event.product = product
        event.product_name = product.name if product else ""
        event.acked_at = now
        event.save(
            update_fields=[
                "status",
                "outcome",
                "outcome_reason",
                "product",
                "product_name",
                "acked_at",
                "updated_at",
            ]
        )
        record_audit(
            action="scanner.event_acked",
            entity_type="scanner_event",
            entity_id=event.pk,
            actor=user,
            request=request,
            branch=event.branch,
            after={
                "outcome": outcome,
                "reason": event.outcome_reason,
                "mode": event.mode,
                "operation": event.operation,
            },
        )
        return Response(event_payload(event))
