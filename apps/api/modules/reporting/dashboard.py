"""Management overview. Sales use the organization's calendar and settlement rules."""
from datetime import datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from modules.accounts.models import UserRole
from modules.branches.models import CashMovement, CashSession, Till
from modules.organizations.models import BusinessUnit
from modules.payments.models import Payment
from modules.purchasing.models import PurchaseOrder
from modules.sales.models import Sale, SaleItem, SaleReturn, SaleReturnLine
from modules.sales.settlement import fully_paid_sales

from .views import money


def overview(view, request):
    user = request.user
    org = user.organization
    if not org:
        raise PermissionDenied("Choose a business account to view its dashboard.")
    try:
        zone = ZoneInfo(org.timezone or "Africa/Nairobi")
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValidationError("Check the business timezone in settings.") from exc
    now = timezone.now()
    today = now.astimezone(zone).date()
    start = datetime.combine(today, time.min, tzinfo=zone)
    end = start + timedelta(days=1)
    week = start - timedelta(days=6)

    def scoped(model):
        return view._scope_branches(model.objects.filter(organization=org), "branch_id")

    def permitted(model, code):
        rows = scoped(model)
        grants = UserRole.objects.filter(user=user, role__permissions__code=code)
        if user.is_superuser or grants.filter(branch__isnull=True).exists():
            return rows
        if not grants.exists():
            return None
        return rows.filter(branch_id__in=grants.values("branch_id"))

    units = scoped(BusinessUnit).order_by("branch__name", "name")
    unit_id = request.query_params.get("business_unit")
    if unit_id:
        try:
            unit_id = UUID(unit_id)
        except ValueError as exc:
            raise ValidationError("Invalid department.") from exc
        if not units.filter(pk=unit_id).exists():
            raise PermissionDenied("Department unavailable.")

    sales = scoped(Sale)
    returns = scoped(SaleReturn).filter(
        status=SaleReturn.Status.COMPLETED, completed_at__gte=start, completed_at__lt=end,
    )
    if unit_id:
        sales = sales.filter(business_unit_id=unit_id)
        returns = returns.filter(sale__business_unit_id=unit_id)
    settled = fully_paid_sales(sales.filter(created_at__gte=week, created_at__lt=end))
    paid = settled.filter(created_at__gte=start)
    lines = SaleItem.objects.filter(sale__in=paid)
    reversals = SaleReturnLine.objects.filter(sale_return__in=returns)
    revenue = money(paid.aggregate(value=Sum("total_amount"))["value"])
    refunds = money(returns.aggregate(value=Sum("refund_amount"))["value"])
    cost = lines.aggregate(
        value=Sum(F("quantity") * F("unit_cost")),
        missing=Count("pk", filter=Q(unit_cost__isnull=True)),
    )
    restored = reversals.aggregate(
        value=Sum(F("quantity") * F("sale_item__unit_cost")),
        missing=Count("pk", filter=Q(sale_item__unit_cost__isnull=True)),
    )
    profit = None
    if not cost["missing"] and not restored["missing"]:
        profit = revenue - refunds - money(cost["value"]) + money(restored["value"])

    series = {
        row["day"]: row["amount"]
        for row in settled.annotate(day=TruncDate("created_at", tzinfo=zone))
        .values("day").annotate(amount=Sum("total_amount")).order_by("day")
    }
    days = [week.date() + timedelta(days=i) for i in range(7)]
    payments = Payment.objects.filter(sale__in=paid, status=Payment.Status.COMPLETED)
    low = view._products.filter(
        organization=org, is_active=True, track_inventory=True,
        report_stock__lte=F("low_stock_threshold"),
    )
    purchases = permitted(PurchaseOrder, "purchases.view")
    sessions = permitted(CashSession, "cash.review")
    drawers = None
    if sessions is not None:
        closed = sessions.filter(closed_at__gte=start, closed_at__lt=end)
        cards = CashMovement.objects.filter(session__in=closed, source=CashMovement.Source.CARD)
        drawers = {
            "open": sessions.filter(status=CashSession.Status.OPEN).count(),
            "active": permitted(Till, "cash.review").filter(is_active=True).count(),
            "cards": money(cards.aggregate(value=Sum("amount"))["value"]),
            "shortages": -money(closed.filter(cash_variance__lt=0).aggregate(
                value=Sum("cash_variance"),
            )["value"]),
        }

    return {
        "currency": org.currency,
        "as_of": now, "date": today, "timezone": str(zone),
        "units": list(units.values("id", "name", "branch__name")),
        "revenue": revenue, "count": paid.count(), "profit": profit, "refunds": refunds,
        "trend": [{"day": day, "amount": series.get(day, 0)} for day in days],
        "recent": list(paid.order_by("-created_at", "pk").values(
            "sale_number", "total_amount", "created_at", "business_unit__name", "payment_method",
        )[:5]),
        "departments": list(paid.values("business_unit_id", "business_unit__name", "branch__name")
                            .annotate(amount=Sum("total_amount"), count=Count("pk"))
                            .order_by("-amount")),
        "cashiers": list(paid.values("cashier__username").annotate(
            amount=Sum("total_amount"), count=Count("pk"),
        ).order_by("-amount")[:5]),
        "products": list(lines.values("product_id", "product__name").annotate(
            amount=Sum(F("subtotal") + F("tax_amount")),
        ).order_by("-amount")[:5]),
        "payments": dict(payments.values("method").annotate(
            amount=Sum("amount"),
        ).order_by().values_list("method", "amount")),
        "unreviewed": payments.filter(
            Payment.manual_confirmation_filter(), manual_reconciled_at__isnull=True,
        ).count(),
        "voids": sales.filter(
            status=Sale.Status.VOIDED, voided_at__gte=start, voided_at__lt=end,
        ).count(),
        "stock": list(low.order_by("report_stock", "name").values(
            "name", "sku", "report_stock", "low_stock_threshold",
        )[:5]),
        "low_count": low.count(),
        "pending": purchases.filter(
            status=PurchaseOrder.Status.SUBMITTED,
        ).count() if purchases is not None else None,
        "drawers": drawers,
    }
