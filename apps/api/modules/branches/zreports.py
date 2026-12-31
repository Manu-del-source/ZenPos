"""Live X previews and immutable, auditable Z closeout snapshots."""

import csv
import hashlib
import json
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from modules.expenses.models import Expense
from modules.payments.models import Payment
from modules.sales.models import Sale, SaleItem, SaleReturn
from modules.sales.settlement import fully_paid_sales

from .closeout import (
    annotate_movements,
    day_bounds,
    organization_zone,
    report_summary,
    session_row,
    spreadsheet_text,
)
from .models import Branch, CashSession, ZReport

ZERO = Decimal("0.00")


def business_date_for(branch):
    return timezone.now().astimezone(organization_zone(branch.organization)).date()


def ensure_branch_day_not_finalized(branch):
    return ensure_date_not_finalized(branch, business_date_for(branch))


def ensure_sale_date_not_finalized(branch, sale):
    sale_date = sale.created_at.astimezone(organization_zone(branch.organization)).date()
    return ensure_date_not_finalized(branch, sale_date)


def ensure_date_not_finalized(branch, day):
    if ZReport.objects.filter(branch=branch, business_date=day).exists():
        raise ValidationError({"detail": "This branch business date has been finalized."})


def _sum(queryset, field):
    return queryset.aggregate(total=Sum(field))["total"] or ZERO


def canonical_checksum(snapshot):
    raw = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def report_payload(report):
    if canonical_checksum(report.snapshot) != report.checksum:
        raise ValidationError({"detail": "Z report integrity check failed; escalate for review."})
    return {
        "id": str(report.pk),
        "business_date": report.business_date.isoformat(),
        "finalized_at": report.finalized_at.isoformat(),
        "finalized_by": report.finalized_by.get_username(),
        "checksum": report.checksum,
        "snapshot": report.snapshot,
    }


def z_csv_rows(snapshot):
    class Echo:
        def write(self, value):
            return value

    writer = csv.writer(Echo())
    yield writer.writerow(("section", "field", "value"))
    for section in ("sales", "returns", "cash"):
        for key, value in snapshot[section].items():
            yield writer.writerow((section, key, spreadsheet_text(value)))
    for key, value in (("expenses", snapshot["expenses"]),):
        yield writer.writerow(("expenses", key, spreadsheet_text(value)))
    for row in snapshot["tax_breakdown"]:
        for key, value in row.items():
            yield writer.writerow(("tax", key, spreadsheet_text(value or "")))
    for session in snapshot["sessions"]:
        for key, value in session.items():
            yield writer.writerow(
                (f"session:{session['session_id']}", key, spreadsheet_text(value))
            )


def build_z_snapshot(branch, business_date):
    organization = branch.organization
    zone = organization_zone(organization)
    start, end = day_bounds(business_date, zone)
    sessions = annotate_movements(
        CashSession.objects.filter(
            branch=branch,
            status=CashSession.Status.CLOSED,
            closed_at__gte=start,
            closed_at__lt=end,
        ).select_related("organization", "branch", "till", "opened_by", "closed_by", "reviewed_by")
    ).order_by("closed_at", "pk")
    session_totals = report_summary(sessions)
    session_rows = [session_row(session) for session in sessions]

    sales = Sale.objects.filter(
        organization=organization,
        branch=branch,
        status=Sale.Status.COMPLETED,
        created_at__gte=start,
        created_at__lt=end,
    )
    completed_payments = Payment.objects.filter(sale__in=sales, status=Payment.Status.COMPLETED)
    sale_total = _sum(sales, "total_amount")
    cash_sales = _sum(completed_payments.filter(method=Payment.Method.CASH), "amount")
    mpesa_sales = _sum(completed_payments.filter(method=Payment.Method.MPESA), "amount")
    discounts = _sum(sales, "discount_amount")
    mixed_sales = _sum(sales.filter(payment_method=Sale.PaymentMethod.SPLIT), "total_amount")

    refunds = SaleReturn.objects.filter(
        organization=organization,
        branch=branch,
        status=SaleReturn.Status.COMPLETED,
        completed_at__gte=start,
        completed_at__lt=end,
    )
    refund_total = _sum(refunds, "refund_amount")
    expenses = Expense.objects.filter(organization=organization, branch=branch, date=business_date)
    gross_expenses = _sum(expenses.filter(reversal_of__isnull=True), "amount")
    reversed_expenses = _sum(expenses.filter(reversal_of__isnull=False), "amount")
    expense_total = gross_expenses - reversed_expenses

    tax_rows = (
        SaleItem.objects.filter(sale__in=sales)
        .values("tax_rate_name", "tax_rate_percent")
        .annotate(net=Sum("subtotal"), tax=Sum("tax_amount"))
        .order_by("tax_rate_name", "tax_rate_percent")
    )
    tax_breakdown = [
        {
            "name": row["tax_rate_name"] or "No tax",
            "rate": str(row["tax_rate_percent"]) if row["tax_rate_percent"] is not None else None,
            # SaleItem.subtotal is the taxable base; tax is reported separately.
            "taxable_sales": str(row["net"] or ZERO),
            "net": str(row["net"] or ZERO),
            "tax": str(row["tax"] or ZERO),
        }
        for row in tax_rows
    ]

    expected = Decimal(session_totals["expected_cash"])
    actual = Decimal(session_totals["counted_cash"])
    variance = actual - expected
    return {
        "report_type": "Z",
        "organization": organization.name,
        "branch": branch.name,
        "branch_id": str(branch.pk),
        "business_date": business_date.isoformat(),
        "timezone": organization.timezone,
        "currency": organization.currency,
        "sales": {
            "count": sales.count(),
            "total": str(sale_total),
            "cash": str(cash_sales),
            "mpesa": str(mpesa_sales),
            "card": str(_sum(completed_payments.filter(method="CARD"), "amount")),
            "mixed": str(mixed_sales),
            "discounts": str(discounts),
        },
        "returns": {"count": refunds.count(), "total": str(refund_total)},
        "expenses": str(expense_total),
        "cash": {
            "opening": session_totals["opening_cash"],
            # Shift adjustments belong to close date. The sales section keeps
            # original payment methods by sale date, even across midnight.
            "cash_sales": session_totals["cash_sales"],
            "card_total": session_totals["card_total"],
            "cash_refunds": session_totals["cash_refunds"],
            "manual_in": session_totals["manual_in"],
            "manual_out": session_totals["manual_out"],
            "cash_drops": session_totals["cash_drops"],
            "expected_closing": str(expected),
            "actual_closing": str(actual),
            "shortage": str(max(-variance, ZERO)),
            "overage": str(max(variance, ZERO)),
            "variance": str(variance),
            "session_count": len(session_rows),
        },
        "tax_breakdown": tax_breakdown,
        "sessions": session_rows,
    }


def build_x_snapshot(branch, business_date):
    """Non-final live preview; includes open and closed shifts touching the date."""
    zone = organization_zone(branch.organization)
    start, end = day_bounds(business_date, zone)
    if business_date == timezone.now().astimezone(zone).date():
        # X reports for today include currently open shifts. Reuse the Z totals
        # and replace the cash panel with a live movement reconciliation.
        from .services import session_cash_totals, session_mpesa_total

        snapshot = build_z_snapshot(branch, business_date)
        open_sessions = list(
            CashSession.objects.filter(branch=branch, status=CashSession.Status.OPEN)
            .select_related("organization", "branch", "till", "opened_by")
            .order_by("created_at", "pk")
        )
        snapshot["report_type"] = "X"
        snapshot["cash"]["session_count"] += len(open_sessions)
        for session in open_sessions:
            live = session_cash_totals(session)
            snapshot["cash"]["opening"] = str(
                Decimal(snapshot["cash"]["opening"]) + session.opening_cash
            )
            snapshot["cash"]["expected_closing"] = str(
                Decimal(snapshot["cash"]["expected_closing"]) + live["expected_cash"]
            )
            for report_key, live_key in (
                ("cash_sales", "cash_in_sales"),
                ("cash_refunds", "cash_out_refunds"),
                ("manual_in", "cash_in_manual"),
                ("manual_out", "cash_out_manual"),
                ("cash_drops", "cash_drops"),
            ):
                snapshot["cash"][report_key] = str(
                    Decimal(snapshot["cash"][report_key]) + live[live_key]
                )
            snapshot["cash"]["actual_closing"] = ""
            # The X totals now include open-shift expectations, so the
            # closed-shift variance is no longer a complete branch-day figure.
            snapshot["cash"]["variance"] = ""
            snapshot["cash"]["shortage"] = ""
            snapshot["cash"]["overage"] = ""
            snapshot["sessions"].append(
                {
                    "session_id": str(session.pk),
                    "branch": branch.name,
                    "till": session.till.name,
                    "opened_by": session.opened_by.get_username(),
                    "closed_by": "",
                    "opened_at": session.created_at.astimezone(zone).isoformat(),
                    "closed_at": "OPEN",
                    "card_total": "",
                    "mpesa_total": str(session_mpesa_total(session)),
                    "currency": branch.organization.currency,
                    "opening_cash": str(session.opening_cash),
                    "expected_cash": str(live["expected_cash"]),
                    "counted_cash": "",
                    "cash_variance": "",
                }
            )
        return snapshot
    # Historical X previews use the actual sales and closed shift rows for the
    # selected day, without creating an immutable record.
    snapshot = build_z_snapshot(branch, business_date)
    snapshot["report_type"] = "X"
    return snapshot


@transaction.atomic
def finalize_z_report(*, branch, business_date, actor, request=None):
    branch = Branch.objects.select_for_update().select_related("organization").get(pk=branch.pk)
    zone = organization_zone(branch.organization)
    if business_date != timezone.now().astimezone(zone).date():
        raise ValidationError(
            {"date": "A Z report can only finalize the current local business date."}
        )
    if CashSession.objects.filter(branch=branch, status=CashSession.Status.OPEN).exists():
        raise ValidationError(
            {"detail": "Close every till session in this branch before finalizing Z."}
        )
    start, end = day_bounds(business_date, zone)
    if CashSession.objects.filter(
        branch=branch,
        status=CashSession.Status.CLOSED,
        closed_at__gte=start,
        closed_at__lt=end,
    ).filter(Q(expected_cash__isnull=True) | Q(counted_cash__isnull=True)).exists():
        raise ValidationError(
            {"detail": "Resolve closed shifts with missing cash counts before finalizing Z."}
        )
    if Payment.objects.filter(
        sale__branch=branch,
        sale__created_at__gte=start,
        sale__created_at__lt=end,
        method=Payment.Method.CASH,
        status=Payment.Status.COMPLETED,
        sale__cash_session__isnull=True,
    ).exists():
        raise ValidationError(
            {"detail": "Assign every cash sale to a till session before finalizing Z."}
        )
    if Payment.objects.filter(
        sale__branch=branch,
        sale__created_at__gte=start,
        sale__created_at__lt=end,
        status=Payment.Status.PENDING,
    ).exists():
        raise ValidationError({"detail": "Resolve pending payments before finalizing Z."})
    todays_sales = Sale.objects.filter(
        branch=branch,
        status=Sale.Status.COMPLETED,
        created_at__gte=start,
        created_at__lt=end,
    )
    settled_sales = fully_paid_sales(todays_sales).values("pk")
    if todays_sales.exclude(pk__in=settled_sales).exists():
        raise ValidationError({"detail": "Settle every sale before finalizing Z."})
    if SaleReturn.objects.filter(
        branch=branch,
        created_at__gte=start,
        created_at__lt=end,
        status__in=(SaleReturn.Status.REQUESTED, SaleReturn.Status.AUTHORIZED),
    ).exists():
        raise ValidationError({"detail": "Resolve pending returns before finalizing Z."})
    if ZReport.objects.filter(branch=branch, business_date=business_date).exists():
        raise ValidationError(
            {"detail": "This branch business date already has a finalized Z report."}
        )

    snapshot = build_z_snapshot(branch, business_date)
    finalized_at = timezone.now()
    try:
        report = ZReport.objects.create(
            organization=branch.organization,
            branch=branch,
            business_date=business_date,
            finalized_by=actor,
            finalized_at=finalized_at,
            snapshot=snapshot,
            checksum=canonical_checksum(snapshot),
        )
    except IntegrityError as exc:
        raise ValidationError(
            {"detail": "This Z report was finalized by another request."}
        ) from exc
    from modules.core.audit import record_audit

    record_audit(
        action="cash.z_report.finalized",
        entity_type="z_report",
        entity_id=report.pk,
        actor=actor,
        request=request,
        branch=branch,
        after={"business_date": business_date.isoformat(), "checksum": report.checksum},
    )
    return report
