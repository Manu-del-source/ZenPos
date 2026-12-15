"""Shared definition of a settled sale for revenue and refund safety."""

from django.db.models import F, OuterRef, Subquery, Sum

from .models import Sale


def fully_paid_sales(queryset):
    """Keep only non-voided sales backed by a complete payment balance.

    A Sale row is created before external payment confirmation, so its
    COMPLETED status alone does not mean money was received. Use a correlated
    aggregate rather than joining payments to sales: split payments must not
    multiply sale totals, item counts, or costs in reporting.
    A missing payment is not evidence of settlement, even for legacy rows.
    """
    from modules.payments.models import Payment

    settled_totals = (
        Payment.objects.filter(sale_id=OuterRef("pk"), status=Payment.Status.COMPLETED)
        .order_by()
        .values("sale_id")
        .annotate(total=Sum("amount"))
        .values("total")
    )
    return (
        queryset.filter(status=Sale.Status.COMPLETED)
        .alias(settled_total=Subquery(settled_totals))
        .filter(settled_total__gte=F("total_amount"))
    )
