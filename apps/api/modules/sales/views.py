import uuid
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.status import HTTP_400_BAD_REQUEST as HTTP_BAD_REQUEST

from modules.accounts.stations import allows_till, check_sale, restaurant, sale_scope, station
from modules.branches.models import Branch, CashSession
from modules.catalog.models import Product
from modules.core.audit import record_audit
from modules.core.mixins import BranchScopedMixin
from modules.organizations.models import BusinessUnit, Organization

from .held import handle_baskets
from .models import (
    RestaurantBill,
    RestaurantOrder,
    RestaurantTable,
    Sale,
    SaleItem,
    SaleReturn,
)
from .receipts import (
    COLUMNS_58MM,
    COLUMNS_80MM,
    COLUMNS_80MM_WIDE,
    build_receipt_context,
    receipt_rows,
    render_thermal_receipt,
)
from .recipes import consume_recipe_ingredients
from .restaurant import (
    active_order_items,
    derived_order_status,
    occupied_orders,
    order_item_totals,
    restaurant_departments,
    table_is_occupied,
)
from .restaurant_bills import build_split_bills
from .serializers import (
    KitchenOrderSerializer,
    RestaurantCheckoutSaleSerializer,
    RestaurantCheckoutSerializer,
    RestaurantMenuItemSerializer,
    RestaurantOrderAdditionSerializer,
    RestaurantOrderSerializer,
    RestaurantSplitBillSerializer,
    SaleReturnSerializer,
    SaleSerializer,
    require_order_revision,
)
from .services import complete_return, void_sale
from .settlement import fully_paid_sales


class SaleViewSet(
    BranchScopedMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Completed sales.

    There is no update and no delete: a completed sale is a financial record, and
    its stock effects are applied at creation. Editing the totals afterwards
    would let the record and the shelf disagree, and deleting it would erase the
    revenue. Corrections go through ``void``, which reverses the money and the
    stock together and leaves both facts in the log.

    Two scopes apply. The organization comes from the sale's own tenant column;
    the branch narrows reads to the caller's postings, so a supervisor cannot
    reconcile another shop's till. A branch sale with no branch (written before
    branches were recorded) stays visible to head office only.
    """

    queryset = Sale.objects.select_related(
        "cashier", "customer", "branch", "business_unit", "voided_by"
    ).prefetch_related("items", "payments")
    serializer_class = SaleSerializer
    organization_field = "organization"
    branch_field = "branch"

    required_permissions = ("sales.view",)
    required_permissions_by_action = {
        "create": ("sales.create",),
        "held": ("sales.create",),
        "register": ("sales.create",),
        "void": ("sales.refund",),
        "reports": ("reports.view",),
        "return_items": ("returns.request",),
    }

    @action(detail=False, methods=["get", "post"])
    def held(self, request):
        return handle_baskets(self, request)

    @action(detail=False, methods=["post"], url_path="register")
    def register(self, request):
        from .register import run

        return Response(run(self, request))

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action in {"receipt", "reprints", "reprint"}:
            user = self.request.user
            if not user.is_superuser:
                grants = user.user_roles.filter(role__permissions__code="sales.view")
                if not grants.filter(branch_id=None).exists():
                    queryset = queryset.filter(branch_id__in=grants.values("branch_id"))
                supervisors = grants.filter(
                    role__is_system=True, role__name__in=["ADMIN", "MANAGER"]
                )
                if not supervisors.filter(branch_id=None).exists():
                    queryset = queryset.filter(
                        Q(cashier=user) | Q(branch_id__in=supervisors.values("branch_id"))
                    )
        if self.action in {"receipt", "reprint"}:
            queryset = queryset.prefetch_related("items__product")
        employee = station(self.request.user)
        if employee:
            queryset = queryset.filter(**sale_scope(employee))
        params = self.request.query_params

        status_param = params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param.upper())

        business_unit = params.get("business_unit")
        if business_unit:
            queryset = queryset.filter(business_unit_id=business_unit)

        payment_method = params.get("payment_method")
        if payment_method:
            queryset = queryset.filter(payment_method=payment_method.upper())

        # A manager reconciling a shop can ask for it explicitly; the scoping
        # above already refuses a branch they are not posted to.
        branch = params.get("branch")
        if branch:
            queryset = queryset.filter(branch_id=branch)

        date_from = parse_date(params.get("date_from", "") or "")
        if date_from:
            queryset = queryset.filter(created_at__date__gte=date_from)

        date_to = parse_date(params.get("date_to", "") or "")
        if date_to:
            queryset = queryset.filter(created_at__date__lte=date_to)

        search = params.get("search")
        if search:
            queryset = queryset.filter(
                Q(sale_number__icontains=search)
                | Q(customer__name__icontains=search)
                | Q(customer__phone__icontains=search)
                | Q(cashier__username__icontains=search)
            )

        return queryset

    def perform_create(self, serializer):
        """Bind the sale to the authenticated cashier, ignoring any client value.

        The organization and branch come with the cashier and the resolved
        branch, so the organization-scoping mixin's ``perform_create`` is
        intentionally not what runs here: it stamps a single direct field.
        """
        branch = serializer.validated_data.get("branch")
        if branch is not None:
            self.assert_branch_access(branch.pk)
            self.assert_branch_permissions(branch.pk)
        else:
            self.assert_branch_permissions(None)
        serializer.save(cashier=self.request.user)

    def create(self, request, *args, **kwargs):
        """Create a sale, or return the one this request already created.

        Resolve a retry before serializer validation: a replay must not be
        rejected by changed catalogue or stock state, and must never create a
        second payment or inventory movement.
        """
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Validate tenant-bound fields (especially products) before resolving
        # the replay. This rejects cross-tenant payloads while still avoiding
        # stock/catalogue-state checks performed during serializer.create().
        reference = str(serializer.validated_data.get("client_reference", "") or "").strip()
        if reference:
            existing = Sale.objects.filter(
                organization_id=request.user.organization_id,
                client_reference=reference,
            ).first()
            if existing is not None:
                # Idempotency is tenant-wide, but the replay response must
                # still respect the caller's branch-level visibility.
                if existing.branch_id is not None:
                    self.assert_branch_access(existing.branch_id)
                self.assert_branch_permissions(existing.branch_id)
                check_sale(request.user, existing)
                return Response(self.get_serializer(existing).data, status=200)

        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        status_code = 200 if serializer.replayed else 201
        return Response(serializer.data, status=status_code, headers=headers)

    @action(detail=True, methods=["post"], url_path="returns")
    def return_items(self, request, pk=None):
        """Cashier requests a return against this sale."""
        sale = self.get_object()
        payload = {**request.data, "sale": str(sale.pk)}
        serializer = SaleReturnSerializer(data=payload, context={"request": request})
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            if sale.branch_id is not None:
                from modules.branches.models import Branch
                from modules.branches.zreports import ensure_sale_date_not_finalized

                branch = (
                    Branch.objects.select_for_update()
                    .select_related("organization")
                    .get(pk=sale.branch_id)
                )
                ensure_sale_date_not_finalized(branch, sale)
            serializer.save(requested_by=request.user, number=_next_return_number())
            ret = serializer.instance
            record_audit(
                action="return.requested",
                entity_type="sale_return",
                entity_id=ret.pk,
                actor=request.user,
                request=request,
                branch=sale.branch,
                after={"sale": sale.sale_number, "reason": ret.reason},
            )
        return Response(SaleReturnSerializer(ret, context={"request": request}).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        """Cancel a sale: refund its payments, put its stock back, keep the row.

        Requires ``sales.refund`` — turning money around is a supervisor act,
        not a cashier one. Repeating the request is safe: a voided sale is
        returned unchanged rather than restored twice.
        """
        sale = self.get_object()
        reason = str(request.data.get("reason", "") or "").strip()

        if sale.status == Sale.Status.VOIDED:
            return Response(SaleSerializer(sale, context={"request": request}).data)

        sale = void_sale(sale=sale, actor=request.user, reason=reason, request=request)
        record_audit(
            action="sale.void_requested",
            entity_type="sale",
            entity_id=sale.pk,
            actor=request.user,
            request=request,
            after={"sale_number": sale.sale_number, "reason": reason},
        )
        return Response(SaleSerializer(sale, context={"request": request}).data)

    @action(detail=False, methods=["get"])
    def reprints(self, request):
        sales = self.get_queryset().filter(status=Sale.Status.COMPLETED)
        number = request.query_params.get("number", "").strip()
        if number:
            sales = sales.filter(sale_number__icontains=number)
        sales = sales.annotate(
            settled=Sum("payments__amount", filter=Q(payments__status="COMPLETED"))
        ).filter(settled__gte=F("total_amount"))
        rows = sales.order_by("-created_at", "-pk").values(
            "id", "sale_number", "created_at", "total_amount", "payment_method"
        )
        return Response(list(rows[:25]))

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def reprint(self, request, pk=None):
        sale = self.get_object()
        if (
            sale.status != Sale.Status.COMPLETED
            or SaleSerializer().get_payment_status(sale) != "PAID"
        ):
            raise ValidationError("Only completed, paid sales can be reprinted.")
        width = request.data.get("width", "80")
        if width not in ("58", "80"):
            raise ValidationError("Select 58 or 80 mm paper.")
        columns = COLUMNS_58MM if width == "58" else COLUMNS_80MM
        text = render_thermal_receipt(build_receipt_context(sale), columns=columns)
        record_audit(
            action="sale.reprint_requested",
            entity_type="sale",
            entity_id=sale.pk,
            actor=request.user,
            branch=sale.branch,
            request=request,
            after={"sale_number": sale.sale_number, "width": width},
        )
        return Response(
            {"text": "DUPLICATE RECEIPT\n" + text}, headers={"Cache-Control": "no-store"}
        )

    @action(detail=True, methods=["get"], url_path="receipt", url_name="receipt")
    def receipt(self, request, pk=None):
        """Printable receipt for one recorded sale.

        Served through ``get_queryset``, so it requires ``sales.view`` and
        returns 404 across the tenant *and* branch boundary, consistent with
        every other sale route. ``?paper=a4`` widens the HTML for A4;
        ``?output=thermal`` renders the plain-text 42/48-column source a POS
        terminal pipes to a thermal printer. Use width=58 for 32 columns.
        """
        sale = self.get_object()
        context = build_receipt_context(sale)

        if request.query_params.get("output") == "thermal":
            widths = {"48": COLUMNS_80MM_WIDE, "58": COLUMNS_58MM}
            columns = widths.get(request.query_params.get("width"), COLUMNS_80MM)
            text = render_thermal_receipt(context, columns=columns)
            response = HttpResponse(text, content_type="text/plain; charset=utf-8")
            response["Content-Disposition"] = f'inline; filename="{sale.sale_number}.txt"'
            return response

        paper = request.query_params.get("paper", "80mm")
        if paper not in {"58mm", "80mm", "a4"}:
            raise Http404("Unknown paper size.")
        return render(
            request,
            "sales/receipt.html",
            {"sale_number": sale.sale_number, "rows": receipt_rows(context), "paper": paper},
        )

    @action(detail=False, methods=["get"])
    def reports(self, request):
        """Summary for the requested range.

        Reads through ``get_queryset`` so the figures respect the same scoping
        as the sales they summarise, and excludes voided sales: a reversed sale
        is not revenue. Phase 10 replaces this with branch-aware reporting
        driven by the inventory ledger.
        """
        range_type = request.query_params.get("range", "today")

        now = timezone.now()
        if range_type == "weekly":
            start_date = now - timedelta(days=7)
        elif range_type == "monthly":
            start_date = now - timedelta(days=30)
        else:
            start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)

        sales = fully_paid_sales(self.get_queryset().filter(created_at__gte=start_date))

        # Materialised on purpose: a queryset inside a Response is only
        # serialisable by accident, and stops being so the moment anything
        # JSON-encodes the payload.
        top_products = list(
            SaleItem.objects.filter(sale__in=sales)
            .values("product__name")
            .annotate(total_sold=Sum("quantity"), revenue=Sum("subtotal"))
            .order_by("-total_sold")[:5]
        )

        return Response(
            {
                "total_revenue": sales.aggregate(Sum("total_amount"))["total_amount__sum"] or 0,
                "total_sales": sales.count(),
                "top_products": top_products,
            }
        )


def _next_return_number() -> str:
    last = SaleReturn.objects.order_by("-number").values_list("number", flat=True).first()
    if last is None or not last.startswith("RET-"):
        return "RET-000001"
    return f"RET-{int(last[4:]) + 1:06d}"


class SaleReturnViewSet(
    BranchScopedMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    queryset = SaleReturn.objects.select_related(
        "sale", "branch", "customer", "requested_by", "authorized_by", "completed_by"
    ).prefetch_related("lines__product")
    serializer_class = SaleReturnSerializer
    organization_field = "organization"
    branch_field = "branch"

    required_permissions = ("sales.view",)
    required_permissions_by_action = {
        "create": ("returns.request",),
        "authorize": ("sales.refund",),
        "complete": ("sales.refund",),
        "reject": ("sales.refund",),
        "cancel": ("returns.request",),
    }

    def get_queryset(self):
        queryset = super().get_queryset()
        employee = station(self.request.user)
        if employee:
            queryset = queryset.filter(**sale_scope(employee, "sale__"))
        params = self.request.query_params
        status_param = params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param.upper())
        sale = params.get("sale")
        if sale:
            queryset = queryset.filter(sale_id=sale)
        reason = params.get("reason")
        if reason:
            queryset = queryset.filter(reason=reason.upper())
        return queryset

    def perform_create(self, serializer):
        sale = serializer.validated_data.get("sale")
        if sale is not None:
            if sale.branch_id is not None:
                self.assert_branch_access(sale.branch_id)
            self.assert_branch_permissions(sale.branch_id)
        with transaction.atomic():
            serializer.save(requested_by=self.request.user, number=_next_return_number())
            ret = serializer.instance
            record_audit(
                action="return.requested",
                entity_type="sale_return",
                entity_id=ret.pk,
                actor=self.request.user,
                request=self.request,
                branch=ret.branch,
                after={"sale": str(ret.sale_id), "reason": ret.reason},
            )

    def _lock(self):
        obj = self.get_object()
        return SaleReturn.objects.select_for_update().select_related("sale").get(pk=obj.pk)

    @action(detail=True, methods=["post"])
    def authorize(self, request, pk=None):
        with transaction.atomic():
            ret = self._lock()
            if not ret.can_transition_to(SaleReturn.Status.AUTHORIZED):
                return Response(
                    {"detail": f"Cannot authorize a return in status {ret.status}."},
                    status=HTTP_BAD_REQUEST,
                )
            ret.status = SaleReturn.Status.AUTHORIZED
            ret.authorized_by = request.user
            ret.authorized_at = timezone.now()
            ret.save(update_fields=["status", "authorized_by", "authorized_at"])
            record_audit(
                action="refund.authorized",
                entity_type="sale_return",
                entity_id=ret.pk,
                actor=request.user,
                request=request,
                branch=ret.branch,
                after={"status": ret.status, "sale": str(ret.sale_id)},
            )
        return Response(self.get_serializer(ret).data)

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        with transaction.atomic():
            ret = self._lock()
            if ret.status == SaleReturn.Status.REQUESTED:
                ret.status = SaleReturn.Status.AUTHORIZED
                ret.authorized_by = request.user
                ret.authorized_at = timezone.now()
                ret.save(update_fields=["status", "authorized_by", "authorized_at"])
                record_audit(
                    action="refund.authorized",
                    entity_type="sale_return",
                    entity_id=ret.pk,
                    actor=request.user,
                    request=request,
                    branch=ret.branch,
                    after={"status": ret.status},
                )
            ret = complete_return(sale_return=ret, actor=request.user, request=request)
        return Response(self.get_serializer(ret).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        with transaction.atomic():
            ret = self._lock()
            if not ret.can_transition_to(SaleReturn.Status.REJECTED):
                return Response(
                    {"detail": f"Cannot reject a return in status {ret.status}."},
                    status=HTTP_BAD_REQUEST,
                )
            ret.status = SaleReturn.Status.REJECTED
            ret.save(update_fields=["status"])
            record_audit(
                action="return.rejected",
                entity_type="sale_return",
                entity_id=ret.pk,
                actor=request.user,
                request=request,
                branch=ret.branch,
                after={"status": ret.status},
            )
        return Response(self.get_serializer(ret).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        with transaction.atomic():
            ret = self._lock()
            if not ret.can_transition_to(SaleReturn.Status.CANCELLED):
                return Response(
                    {"detail": f"Cannot cancel a return in status {ret.status}."},
                    status=HTTP_BAD_REQUEST,
                )
            ret.status = SaleReturn.Status.CANCELLED
            ret.save(update_fields=["status"])
            record_audit(
                action="return.cancelled",
                entity_type="sale_return",
                entity_id=ret.pk,
                actor=request.user,
                request=request,
                branch=ret.branch,
                after={"status": ret.status},
            )
        return Response(self.get_serializer(ret).data)


class RestaurantOrderViewSet(
    BranchScopedMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    queryset = RestaurantOrder.objects.select_related(
        "organization", "branch", "business_unit", "created_by", "sale"
    ).prefetch_related(
        "items__product",
        "sale__payments",
        "bills__lines__order_item__product",
        "bills__sale__payments",
    )
    serializer_class = RestaurantOrderSerializer
    organization_field = "organization"
    branch_field = "branch"
    required_permissions = ("restaurant.orders.view",)
    required_permissions_by_action = {
        "create": ("restaurant.orders.view", "restaurant.orders.create"),
        "add_items": ("restaurant.orders.view", "restaurant.orders.create"),
        "send": ("restaurant.orders.view", "restaurant.orders.create"),
        "serve": ("restaurant.orders.view", "restaurant.orders.serve"),
        "cancel": ("restaurant.orders.view", "restaurant.orders.cancel"),
        "checkout": ("restaurant.orders.view", "sales.create", "sales.view"),
        "menu": ("restaurant.orders.create",),
        "kitchen": ("restaurant.kitchen.view",),
        "ready": ("restaurant.kitchen.view", "restaurant.kitchen.ready"),
        "ready_item": ("restaurant.kitchen.view", "restaurant.kitchen.ready"),
        "serve_item": ("restaurant.orders.view", "restaurant.orders.serve"),
        "cancel_item": ("restaurant.orders.view", "restaurant.orders.cancel"),
        "transfer": ("restaurant.orders.view", "restaurant.orders.create"),
        "split_bills": ("restaurant.orders.view", "sales.create"),
        "clear_bills": ("restaurant.orders.view", "sales.create"),
        "checkout_bill": ("restaurant.orders.view", "sales.create", "sales.view"),
    }

    def get_serializer_class(self):
        if self.action in {"kitchen", "ready", "ready_item"}:
            return KitchenOrderSerializer
        if self.action == "menu":
            return RestaurantMenuItemSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .filter(
                organization__business_type__in=(
                    Organization.BusinessType.RESTAURANT,
                    Organization.BusinessType.HYBRID,
                )
            )
        )
        employee = station(self.request.user)
        if employee:
            if not restaurant(employee):
                return queryset.none()
            queryset = queryset.filter(business_unit_id=employee.assigned_unit_id)
        status_value = self.request.query_params.get("status")
        unit_id = self.request.query_params.get("business_unit")
        if status_value and not self._live_list():
            queryset = queryset.filter(status=status_value.upper())
        if unit_id:
            try:
                unit_id = uuid.UUID(unit_id)
            except ValueError as exc:
                raise ValidationError({"business_unit": "Invalid business unit."}) from exc
            queryset = queryset.filter(business_unit_id=unit_id)
        if self.action == "list":
            # A fixed restaurant till receives one customer's slip at a time.
            # Never fall back to a table or partial match for payment.
            if "order_number" in self.request.query_params or employee:
                number = self.request.query_params.get("order_number", "").strip().upper()
                if not number or len(number) > 40 or "\x00" in number:
                    return queryset.none()
                return queryset.filter(order_number=number, status=RestaurantOrder.Status.SERVED)
            search = self.request.query_params.get("search", "").strip()
            if search:
                queryset = queryset.filter(
                    Q(order_number__icontains=search) | Q(table_reference__icontains=search)
                )
        return queryset

    def _live_list(self):
        return self.action == "list" and self.request.query_params.get("live") == "1"

    def list(self, request, *args, **kwargs):
        if not self._live_list():
            return super().list(request, *args, **kwargs)
        # Apply the same scope and settlement rules as table occupancy. Counts
        # cover the entire department even when filtering a single queue page.
        live = occupied_orders(self.filter_queryset(self.get_queryset()))
        counts = dict(live.order_by().values_list("status").annotate(total=Count("pk")))
        selected = request.query_params.get("status")
        if selected:
            live = live.filter(status=selected.upper())
        page = self.paginate_queryset(live)
        rows = self.get_serializer(page if page is not None else live, many=True).data
        response = (
            self.get_paginated_response(rows) if page is not None else Response({"results": rows})
        )
        response.data["status_counts"] = counts
        return response

    @action(detail=False, methods=["get"])
    def menu(self, request):
        """Only explicitly enabled products for the selected department."""
        try:
            branch_id = uuid.UUID(request.query_params.get("branch", ""))
        except ValueError as exc:
            raise ValidationError({"branch": "Choose a valid branch."}) from exc

        branch = get_object_or_404(
            Branch,
            pk=branch_id,
            organization_id=request.user.organization_id,
            is_active=True,
            organization__business_type__in=(
                Organization.BusinessType.RESTAURANT,
                Organization.BusinessType.HYBRID,
            ),
        )
        self.assert_branch_access(branch.pk)
        self.assert_branch_permissions(branch.pk)
        try:
            unit_id = uuid.UUID(request.query_params.get("business_unit", ""))
        except ValueError as exc:
            raise ValidationError({"business_unit": "Choose a valid department."}) from exc
        unit = get_object_or_404(
            restaurant_departments(BusinessUnit.objects.all()),
            pk=unit_id,
            branch=branch,
            organization_id=branch.organization_id,
        )
        employee = station(request.user)
        if employee and employee.assigned_unit_id != unit.pk:
            raise ValidationError({"business_unit": "Use your assigned department."})
        products = Product.objects.filter(
            organization_id=branch.organization_id,
            is_active=True,
            deleted_at__isnull=True,
            restaurant_menu_entries__business_unit=unit,
            restaurant_menu_entries__is_active=True,
        ).annotate(section=F("restaurant_menu_entries__section"))
        sections = products.order_by("section").values_list("section", flat=True).distinct()
        section = request.query_params.get("section")
        if section:
            products = products.filter(section=section)
        search = request.query_params.get("search", "").strip()
        if search:
            products = products.filter(Q(name__icontains=search) | Q(sku__icontains=search))
        products = products.order_by("section", "name", "id")
        page = self.paginate_queryset(products)
        if page is not None:
            response = self.get_paginated_response(self.get_serializer(page, many=True).data)
            if request.query_params.get("include_sections") == "1":
                response.data["sections"] = list(sections)
            return response
        return Response(self.get_serializer(products, many=True).data)

    @action(detail=False, methods=["get"])
    def kitchen(self, request):
        """FIFO active preparation tickets; kitchen staff do not get order totals."""
        queryset = (
            self.get_queryset()
            .filter(
                status__in=(RestaurantOrder.Status.SENT, RestaurantOrder.Status.READY),
            )
            .order_by(F("ready_at").asc(nulls_first=True), "sent_at", "id")
        )
        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(queryset, many=True).data)

    def create(self, request, *args, **kwargs):
        # Validate the requested branch and its permissions before resolving
        # an idempotency reference. Replays must not bypass branch checks.
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(
            serializer.data,
            status=200 if serializer.replayed else 201,
            headers=self.get_success_headers(serializer.data),
        )

    def perform_create(self, serializer):
        branch = serializer.validated_data["branch"]
        self.assert_branch_access(branch.pk)
        self.assert_branch_permissions(branch.pk)
        order_number = f"R-{uuid.uuid4().hex[:10].upper()}"
        serializer.save(order_number=order_number)
        if serializer.replayed:
            return
        order = serializer.instance
        record_audit(
            action="restaurant_order.created",
            entity_type="restaurant_order",
            entity_id=order.pk,
            actor=self.request.user,
            request=self.request,
            branch=order.branch,
            after={
                "order_number": order.order_number,
                "order_type": order.order_type,
                "business_unit": str(order.business_unit_id),
                "total_amount": str(order.total_amount),
                "line_count": order.items.count(),
            },
        )

    @action(detail=True, methods=["post"], url_path="add-items")
    def add_items(self, request, pk=None):
        """Append one idempotent round under the same row lock as checkout."""
        visible = self.get_object()
        data = RestaurantOrderAdditionSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            order = RestaurantOrder.objects.select_for_update().get(pk=visible.pk)
            replay = data.append(order, request=request)
            return Response(self.get_serializer(order).data, status=200 if replay else 201)

    def _transition(self, request, target_status, timestamp_field=None):
        visible = self.get_object()
        with transaction.atomic():
            order = RestaurantOrder.objects.select_for_update().get(pk=visible.pk)
            require_order_revision(order, request.data)
            if not order.can_transition_to(target_status):
                return Response(
                    {"detail": f"Cannot move an order from {order.status} to {target_status}."},
                    status=HTTP_BAD_REQUEST,
                )
            # A second round never re-prepares or re-serves older lines.
            statuses = RestaurantOrder.Status
            now = timezone.now()
            if target_status == statuses.CANCELLED:
                if order.items.filter(preparation_status=statuses.SERVED).exists():
                    raise ValidationError(
                        {"detail": "Previously served items cannot be cancelled with this order."}
                    )
                if (
                    order.bills.filter(sale__isnull=False)
                    .exclude(sale__status=Sale.Status.VOIDED)
                    .exists()
                ):
                    raise ValidationError(
                        {
                            "detail": (
                                "This order has a billed split bill; settle or void its "
                                "sale before cancelling the order."
                            )
                        }
                    )
                order.bills.all().delete()
                reason = str(request.data.get("reason", "") or "").strip()
                order.items.filter(
                    preparation_status__in=(statuses.OPEN, statuses.SENT, statuses.READY)
                ).update(
                    preparation_status=statuses.CANCELLED,
                    cancelled_at=now,
                    cancel_reason=reason[:255],
                )
            else:
                previous_line_state = {
                    statuses.SENT: statuses.OPEN,
                    statuses.READY: statuses.SENT,
                    statuses.SERVED: statuses.READY,
                }[target_status]
                pending = order.items.filter(preparation_status=previous_line_state)
                if not pending.exists():
                    raise ValidationError({"detail": "No items are awaiting this action."})
                if target_status == statuses.SENT:
                    consume_recipe_ingredients(order, request=request, lines=pending)
                line_timestamp = {
                    statuses.READY: "ready_at",
                    statuses.SERVED: "served_at",
                }.get(target_status)
                updates = {"preparation_status": target_status}
                if line_timestamp:
                    updates[line_timestamp] = now
                pending.update(**updates)
            before = order.status
            order.status = target_status
            fields = ["status", "updated_at"]
            if timestamp_field:
                setattr(order, timestamp_field, now)
                fields.append(timestamp_field)
            if target_status == RestaurantOrder.Status.CANCELLED:
                reason = str(request.data.get("reason", "") or "").strip()
                order.cancel_reason = reason[:255]
                order.cancelled_at = now
                fields.extend(["cancel_reason", "cancelled_at"])
            order.save(update_fields=fields)
            record_audit(
                action=f"restaurant_order.{target_status.lower()}",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                before={"status": before},
                after={"status": order.status, "order_number": order.order_number},
            )
        return Response(self.get_serializer(order).data)

    def _lock_visible_order(self):
        visible = self.get_object()
        return RestaurantOrder.objects.select_for_update().get(pk=visible.pk)

    def _lock_line(self, order, item_id):
        from modules.sales.models import RestaurantOrderItem

        try:
            return order.items.select_for_update().get(pk=int(item_id))
        except (RestaurantOrderItem.DoesNotExist, TypeError, ValueError):
            raise Http404("Order item not found.") from None

    def _sync_order_state(self, order, now):
        """Re-derive the order's status and totals from its active lines."""
        derived = derived_order_status(order)
        if derived != order.status:
            order.status = derived
            if derived == RestaurantOrder.Status.READY and order.ready_at is None:
                order.ready_at = now
            if derived == RestaurantOrder.Status.SERVED and order.served_at is None:
                order.served_at = now
        return derived

    @action(
        detail=True,
        methods=["post"],
        url_path=r"items/(?P<item_id>[^/.]+)/ready",
        url_name="item-ready",
    )
    def ready_item(self, request, pk=None, item_id=None):
        """Mark one kitchen line ready; the order turns READY when all are."""
        statuses = RestaurantOrder.Status
        with transaction.atomic():
            order = self._lock_visible_order()
            require_order_revision(order, request.data)
            if order.sale_id is not None or order.status == statuses.CANCELLED:
                raise ValidationError({"detail": "This order is billed or cancelled."})
            item = self._lock_line(order, item_id)
            if item.preparation_status != statuses.SENT:
                raise ValidationError(
                    {"detail": f"Cannot mark a {item.preparation_status} item ready."}
                )
            now = timezone.now()
            item.preparation_status = statuses.READY
            item.ready_at = now
            item.save(update_fields=["preparation_status", "ready_at"])
            before = order.status
            derived = self._sync_order_state(order, now)
            order.save(update_fields=["status", "ready_at", "served_at", "updated_at"])
            record_audit(
                action="restaurant_order.item_ready",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                before={"status": before},
                after={
                    "status": derived,
                    "order_number": order.order_number,
                    "item": str(item.pk),
                    "product": str(item.product_id),
                    "quantity": item.quantity,
                },
            )
        return Response(KitchenOrderSerializer(order, context={"request": request}).data)

    @action(
        detail=True,
        methods=["post"],
        url_path=r"items/(?P<item_id>[^/.]+)/serve",
        url_name="item-serve",
    )
    def serve_item(self, request, pk=None, item_id=None):
        """Acknowledge one ready line as delivered to the guest."""
        statuses = RestaurantOrder.Status
        with transaction.atomic():
            order = self._lock_visible_order()
            require_order_revision(order, request.data)
            if order.sale_id is not None or order.status == statuses.CANCELLED:
                raise ValidationError({"detail": "This order is billed or cancelled."})
            item = self._lock_line(order, item_id)
            if item.preparation_status != statuses.READY:
                raise ValidationError({"detail": f"Cannot serve a {item.preparation_status} item."})
            now = timezone.now()
            item.preparation_status = statuses.SERVED
            item.served_at = now
            item.save(update_fields=["preparation_status", "served_at"])
            before = order.status
            derived = self._sync_order_state(order, now)
            order.save(update_fields=["status", "ready_at", "served_at", "updated_at"])
            record_audit(
                action="restaurant_order.item_served",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                before={"status": before},
                after={
                    "status": derived,
                    "order_number": order.order_number,
                    "item": str(item.pk),
                    "product": str(item.product_id),
                    "quantity": item.quantity,
                },
            )
        return Response(self.get_serializer(order).data)

    @action(
        detail=True,
        methods=["post"],
        url_path=r"items/(?P<item_id>[^/.]+)/cancel",
        url_name="item-cancel",
    )
    def cancel_item(self, request, pk=None, item_id=None):
        """Cancel one line with a mandatory reason, recomputing the bill."""
        statuses = RestaurantOrder.Status
        reason = str(request.data.get("reason", "") or "").strip()
        if not reason:
            raise ValidationError({"reason": "A cancellation reason is required."})
        with transaction.atomic():
            order = self._lock_visible_order()
            require_order_revision(order, request.data)
            if order.sale_id is not None:
                raise ValidationError(
                    {"detail": "A billed order cannot be changed. Use a return or void instead."}
                )
            if order.bills.exists():
                raise ValidationError(
                    {"detail": "Clear the split bills before changing order lines."}
                )
            if order.status == statuses.CANCELLED:
                raise ValidationError({"detail": "This order is already cancelled."})
            item = self._lock_line(order, item_id)
            if item.preparation_status == statuses.CANCELLED:
                raise ValidationError({"detail": "This item is already cancelled."})
            if item.preparation_status == statuses.SERVED:
                raise ValidationError({"detail": "A served item cannot be cancelled."})
            was_dispatched = item.preparation_status != statuses.OPEN
            before = {
                "status": order.status,
                "total": str(order.total_amount),
                "revision": order.revision,
            }
            now = timezone.now()
            item.preparation_status = statuses.CANCELLED
            item.cancelled_at = now
            item.cancel_reason = reason[:255]
            item.save(update_fields=["preparation_status", "cancelled_at", "cancel_reason"])

            subtotal, tax, total = order_item_totals(order)
            order.subtotal_amount = subtotal
            order.tax_amount = tax
            order.total_amount = total
            order.revision += 1
            derived = self._sync_order_state(order, now)
            if derived == statuses.CANCELLED:
                order.cancel_reason = reason[:255]
                order.cancelled_at = now
            order.save(
                update_fields=[
                    "status",
                    "revision",
                    "subtotal_amount",
                    "tax_amount",
                    "total_amount",
                    "cancel_reason",
                    "cancelled_at",
                    "ready_at",
                    "served_at",
                    "updated_at",
                ]
            )
            record_audit(
                action="restaurant_order.item_cancelled",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                before=before,
                after={
                    "status": order.status,
                    "order_number": order.order_number,
                    "revision": order.revision,
                    "total": str(order.total_amount),
                    "item": str(item.pk),
                    "product": str(item.product_id),
                    "quantity": item.quantity,
                    "reason": item.cancel_reason,
                    "was_dispatched": was_dispatched,
                    "stock_note": (
                        "Ingredients were already consumed at kitchen dispatch; "
                        "stock is not restored automatically."
                        if was_dispatched
                        else "Line was not dispatched; nothing was consumed."
                    ),
                },
            )
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["post"])
    def transfer(self, request, pk=None):
        """Move a dine-in tab to another free table in the same department."""
        visible = self.get_object()
        table_id = request.data.get("table")
        if not table_id:
            raise ValidationError({"table": "Choose the destination table."})
        with transaction.atomic():
            # Same lock the create path holds, so two transfers/create races
            # on the same department serialize on one row.
            unit = BusinessUnit.objects.select_for_update().get(pk=visible.business_unit_id)
            order = RestaurantOrder.objects.select_for_update().get(pk=visible.pk)
            require_order_revision(order, request.data)
            if order.sale_id is not None:
                raise ValidationError(
                    {"detail": "A billed order cannot be moved. Settle or void the bill first."}
                )
            if order.bills.filter(sale__isnull=False).exists():
                raise ValidationError({"detail": "A partially billed order cannot be moved."})
            if order.status == RestaurantOrder.Status.CANCELLED:
                raise ValidationError({"detail": "This order is cancelled."})
            if order.order_type != RestaurantOrder.OrderType.DINE_IN:
                raise ValidationError({"table": "Only dine-in orders can transfer tables."})
            try:
                target_uuid = uuid.UUID(str(table_id))
            except (TypeError, ValueError):
                raise ValidationError(
                    {"table": "Choose an active table in this department."}
                ) from None
            try:
                target = RestaurantTable.objects.select_for_update().get(pk=target_uuid)
            except RestaurantTable.DoesNotExist:
                raise ValidationError(
                    {"table": "Choose an active table in this department."}
                ) from None
            if target.business_unit_id != unit.pk:
                raise ValidationError({"table": "Choose an active table in this department."})
            if not target.is_active:
                raise ValidationError({"table": "Choose an active table in this department."})
            if target.pk == order.table_id:
                # Idempotent retry of a completed transfer.
                return Response(self.get_serializer(order).data)
            if table_is_occupied(target, exclude_order_id=order.pk):
                raise ValidationError({"table": "The destination table is occupied."})
            before = {
                "table": str(order.table_id) if order.table_id else None,
                "table_reference": order.table_reference,
                "revision": order.revision,
            }
            order.table = target
            order.table_reference = target.name
            order.revision += 1
            order.save(update_fields=["table", "table_reference", "revision", "updated_at"])
            record_audit(
                action="restaurant_order.transferred",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                before=before,
                after={
                    "table": str(target.pk),
                    "table_reference": target.name,
                    "revision": order.revision,
                    "order_number": order.order_number,
                },
            )
        return Response(self.get_serializer(order).data)

    @action(detail=True, methods=["post"], url_path="split-bills")
    def split_bills(self, request, pk=None):
        """Carve a served, unbilled order into named bills that settle separately."""
        visible = self.get_object()
        data = RestaurantSplitBillSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            order = RestaurantOrder.objects.select_for_update().get(pk=visible.pk)
            require_order_revision(order, request.data)
            active = list(active_order_items(order))
            if (
                order.status != RestaurantOrder.Status.SERVED
                or any(line.preparation_status != RestaurantOrder.Status.SERVED for line in active)
                or not active
            ):
                raise ValidationError(
                    {"detail": "Serve all active items before splitting the bill."}
                )
            bills = build_split_bills(
                order,
                mode=data.validated_data["mode"],
                bills=data.validated_data.get("bills"),
                count=data.validated_data.get("count"),
                actor=request.user,
            )
            order.revision += 1
            order.save(update_fields=["revision", "updated_at"])
            record_audit(
                action="restaurant_order.bill_split",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                after={
                    "order_number": order.order_number,
                    "mode": data.validated_data["mode"],
                    "bill_count": len(bills),
                    "amounts": [str(bill.amount) for bill in bills],
                    "revision": order.revision,
                },
            )
        fresh = self.get_queryset().get(pk=order.pk)
        return Response(self.get_serializer(fresh).data, status=201)

    @action(detail=True, methods=["post"], url_path="clear-bills")
    def clear_bills(self, request, pk=None):
        """Remove unbilled split bills so the order can be billed as one sale."""
        visible = self.get_object()
        with transaction.atomic():
            order = RestaurantOrder.objects.select_for_update().get(pk=visible.pk)
            require_order_revision(order, request.data)
            bills = list(order.bills.all())
            if not bills:
                raise ValidationError({"detail": "This order is not split into bills."})
            if any(
                bill.sale_id is not None and bill.sale.status != Sale.Status.VOIDED
                for bill in bills
            ):
                raise ValidationError(
                    {
                        "detail": (
                            "A bill with a sale cannot be cleared. Settle or void its sale first."
                        )
                    }
                )
            order.bills.all().delete()
            order.revision += 1
            order.save(update_fields=["revision", "updated_at"])
            record_audit(
                action="restaurant_order.bills_cleared",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                after={
                    "order_number": order.order_number,
                    "bill_count": len(bills),
                    "revision": order.revision,
                },
            )
        fresh = self.get_queryset().get(pk=order.pk)
        return Response(self.get_serializer(fresh).data)

    def _checkout_target(self, request, order, *, bill=None):
        """Create (or recover) the linked sale for an order or one split bill.

        Both paths share the same rules: an active till in the order's branch,
        the caller's own open shift, and a server-computed bill. A split bill
        carries its own amount and item allocation; an unsplit order bills all
        active lines.
        """
        if bill is None:
            if order.sale_id is not None:
                if request.data.get("payment_method") != order.sale.payment_method:
                    raise ValidationError(
                        {"payment_method": "This order already has a bill. Reload it."}
                    )
                return self.get_serializer(order).data, 200
            if order.bills.exists():
                raise ValidationError(
                    {
                        "detail": (
                            "This order is split into bills. Settle each bill through "
                            "the bill checkout; clear the split to bill it as one sale."
                        )
                    }
                )
            lines = list(active_order_items(order).order_by("id"))
            if (
                order.status != RestaurantOrder.Status.SERVED
                or any(line.preparation_status != RestaurantOrder.Status.SERVED for line in lines)
                or not lines
            ):
                raise ValidationError({"detail": "Mark all order items served before checkout."})
            require_order_revision(order, request.data)
            total = order.total_amount
        else:
            if bill.sale_id is not None:
                if request.data.get("payment_method") != bill.sale.payment_method:
                    raise ValidationError(
                        {"payment_method": "This bill already has a sale. Reload it."}
                    )
                return None, 200
            require_order_revision(order, request.data)
            total = bill.amount

        if not order.branch.is_active or not order.business_unit.is_active:
            raise ValidationError({"detail": "The order's branch and department must be active."})
        if not Decimal("0") < total <= Decimal("99999999.99"):
            raise ValidationError({"detail": "This order total cannot be billed."})
        checkout = RestaurantCheckoutSerializer(
            data=request.data,
            context={"restaurant_order": order, **({"bill": bill} if bill else {})},
        )
        checkout.is_valid(raise_exception=True)
        data = checkout.validated_data
        till = data["till"]
        employee = station(request.user)
        if employee and not allows_till(employee, till):
            raise ValidationError({"till": "Choose an allowed till at your assigned branch."})
        # Lock the current shift through sale creation; a simultaneous close
        # must not leave recorded cash outside a shift.
        session = (
            CashSession.objects.select_for_update()
            .filter(till=till, status=CashSession.Status.OPEN, opened_by=request.user)
            .first()
        )
        if session is None:
            raise ValidationError({"till": "Open your own shift at this till before checkout."})

        if bill is not None:
            payload_items = [
                {"product": str(row.order_item.product_id), "quantity": row.quantity}
                for row in bill.lines.select_related("order_item").order_by("order_item_id")
            ]
        else:
            payload_items = [
                {"product": str(line.product_id), "quantity": line.quantity} for line in lines
            ]
        payload = {
            "branch": str(order.branch_id),
            "business_unit": str(order.business_unit_id),
            "till": str(till.pk),
            "payment_method": data["payment_method"],
            "total_amount": str(total),
            "items": payload_items,
        }
        if "cash_received" in data:
            payload["cash_received"] = str(data["cash_received"])
        serializer = RestaurantCheckoutSaleSerializer(
            data=payload,
            context={
                "request": request,
                "restaurant_order": order,
                **({"bill": bill} if bill else {}),
            },
        )
        serializer.is_valid(raise_exception=True)
        sale = serializer.save(cashier=request.user)
        if bill is not None:
            bill.sale = sale
            bill.save(update_fields=["sale", "updated_at"])
            record_audit(
                action="restaurant_bill.billed",
                entity_type="restaurant_bill",
                entity_id=bill.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                after={
                    "order_number": order.order_number,
                    "position": bill.position,
                    "customer_name": bill.customer_name,
                    "amount": str(bill.amount),
                    "sale": str(sale.pk),
                    "sale_number": sale.sale_number,
                },
            )
        else:
            order.sale = sale
            order.save(update_fields=["sale", "updated_at"])
            record_audit(
                action="restaurant_order.billed",
                entity_type="restaurant_order",
                entity_id=order.pk,
                actor=request.user,
                request=request,
                branch=order.branch,
                after={"sale": str(sale.pk), "sale_number": sale.sale_number},
            )
        return None, 201

    @action(
        detail=True,
        methods=["post"],
        url_path=r"bills/(?P<bill_id>[^/.]+)/checkout",
        url_name="bill-checkout",
    )
    def checkout_bill(self, request, pk=None, bill_id=None):
        """Settle one split bill with its own sale, receipt and payment ledger."""
        visible = self.get_object()
        try:
            bill_uuid = uuid.UUID(str(bill_id))
        except (TypeError, ValueError):
            raise Http404("Bill not found.") from None
        with transaction.atomic():
            order = RestaurantOrder.objects.select_for_update().get(pk=visible.pk)
            try:
                bill = (
                    RestaurantBill.objects.select_for_update(of=("self",))
                    .select_related("sale")
                    .get(pk=bill_uuid, order=order)
                )
            except RestaurantBill.DoesNotExist:
                raise Http404("Bill not found.") from None
            _payload, status_code = self._checkout_target(request, order, bill=bill)
        fresh = self.get_queryset().get(pk=order.pk)
        return Response(self.get_serializer(fresh).data, status=status_code)

    @action(detail=True, methods=["post"])
    def checkout(self, request, pk=None):
        """Create one linked sale for a served order, or safely recover it."""
        visible = self.get_object()
        with transaction.atomic():
            order = RestaurantOrder.objects.select_for_update().get(pk=visible.pk)
            _payload, status_code = self._checkout_target(request, order)
        fresh = self.get_queryset().get(pk=order.pk)
        return Response(self.get_serializer(fresh).data, status=status_code)

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        return self._transition(request, RestaurantOrder.Status.SENT, "sent_at")

    @action(detail=True, methods=["post"])
    def ready(self, request, pk=None):
        return self._transition(request, RestaurantOrder.Status.READY, "ready_at")

    @action(detail=True, methods=["post"])
    def serve(self, request, pk=None):
        return self._transition(request, RestaurantOrder.Status.SERVED, "served_at")

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._transition(request, RestaurantOrder.Status.CANCELLED)
