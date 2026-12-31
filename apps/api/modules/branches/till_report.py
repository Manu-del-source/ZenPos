"""Snapshot one till at close, independently of branch-day finalization."""

from decimal import Decimal

from django.db.models import Sum

from modules.payments.models import Payment
from modules.sales.models import Sale, SaleItem, SaleReturn
from modules.sales.settlement import fully_paid_sales

from .closeout import organization_zone

ZERO = Decimal("0.00")


def total(rows, field="amount"):
    return rows.aggregate(value=Sum(field))["value"] or ZERO


def build_till_report(session, totals):
    sales = Sale.objects.filter(cash_session=session, organization=session.organization)
    paid = fully_paid_sales(sales)
    voids = sales.filter(status=Sale.Status.VOIDED)
    refunds = SaleReturn.objects.filter(sale__in=sales, status=SaleReturn.Status.COMPLETED)
    payments = Payment.objects.filter(sale__in=sales)
    completed = payments.filter(status=Payment.Status.COMPLETED, sale__status=Sale.Status.COMPLETED)
    mobile = completed.filter(method=Payment.Method.MPESA)
    card = totals["card_total"]
    cash = total(completed.filter(method=Payment.Method.CASH)) - card
    card += total(completed.filter(method="CARD"))
    mpesa = total(mobile)
    sales_total = total(paid, "total_amount")
    discounts = total(paid, "discount_amount")
    returns = total(refunds, "refund_amount")
    variance = session.cash_variance
    zone = organization_zone(session.organization)
    employee = getattr(session.opened_by, "employee", None)
    items = SaleItem.objects.filter(sale__in=paid)
    quantities = (
        items.order_by()
        .values("unit_abbreviation")
        .annotate(quantity=Sum("quantity"))
        .order_by("unit_abbreviation")
    )
    return {
        "reference": f"T-{session.pk}",
        "organization": session.organization.name,
        "currency": session.organization.currency,
        "branch": session.branch.name,
        "till": session.till.name,
        "cashier": session.opened_by.get_username(),
        "employee": getattr(employee, "employee_number", ""),
        "closed_by": session.closed_by.get_username(),
        "opened": session.created_at.astimezone(zone).isoformat(),
        "closed": session.closed_at.astimezone(zone).isoformat(),
        "transactions": paid.count(),
        "quantities": [
            [row["unit_abbreviation"] or "units", str(row["quantity"])] for row in quantities
        ],
        "gross": str(sales_total + discounts),
        "discounts": str(discounts),
        "tax": str(total(paid, "tax_amount")),
        "returns": str(returns),
        "net": str(sales_total - returns),
        "cash": str(cash),
        "card": str(card),
        "mpesa": str(mpesa),
        "manual_mpesa": str(total(mobile.filter(Payment.manual_confirmation_filter()))),
        "api_mpesa": str(total(mobile.filter(source=Payment.Source.API))),
        "received": str(cash + card + mpesa),
        "unsettled": sales.filter(status=Sale.Status.COMPLETED).exclude(pk__in=paid).count(),
        "mpesa_exceptions": [
            [status, rows.count(), str(total(rows))]
            for status in (Payment.Status.PENDING, Payment.Status.FAILED, Payment.Status.REFUNDED)
            for rows in [payments.filter(method=Payment.Method.MPESA, status=status)]
        ],
        "voids": voids.count(),
        "void_total": str(total(voids, "total_amount")),
        "refunds": refunds.count(),
        "opening": str(session.opening_cash),
        "drawer_in": str(totals["cash_in_sales"] + totals["card_total"]),
        "drawer_refunds": str(totals["cash_out_refunds"]),
        "manual_in": str(totals["cash_in_manual"]),
        "manual_out": str(totals["cash_out_manual"]),
        "drops": str(totals["cash_drops"]),
        "expected": str(session.expected_cash - session.opening_cash),
        "actual": str(session.counted_cash - session.opening_cash),
        "variance": str(variance),
        "shortage": str(max(-variance, ZERO)),
        "excess": str(max(variance, ZERO)),
        "status": "SHORT" if variance < 0 else "EXCESS" if variance > 0 else "BALANCED",
        "notes": session.close_notes,
    }
