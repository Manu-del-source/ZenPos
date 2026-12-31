"""Read-only operational cash closeout reports, not statutory fiscal reports."""

import csv
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db.models import DecimalField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from rest_framework.exceptions import ValidationError

from modules.payments.models import Payment
from modules.sales.models import Sale

from .models import CashMovement

MONEY_FIELDS = ("opening_cash", "expected_cash", "counted_cash", "cash_variance")
MOVEMENT_FILTERS = {
    "card_total": Q(movements__movement_type="CASH_OUT", movements__source="CARD"),
    "cash_sales": Q(movements__movement_type="CASH_IN", movements__source="SALE"),
    "cash_refunds": Q(movements__movement_type="CASH_OUT", movements__source="REFUND"),
    "manual_in": Q(movements__movement_type="CASH_IN", movements__source__in=["MANUAL", "REFUND"]),
    "manual_out": Q(movements__movement_type="CASH_OUT", movements__source__in=["MANUAL", "SALE"]),
    "cash_drops": Q(movements__movement_type=CashMovement.Type.CASH_DROP),
}
MPESA_FIELDS = ("mpesa_total",)
COLUMNS = (
    "session_id",
    "branch",
    "till",
    "opened_by",
    "closed_by",
    "opened_at",
    "closed_at",
    "currency",
    *MONEY_FIELDS,
    *MOVEMENT_FILTERS,
    *MPESA_FIELDS,
    "reviewed_by",
    "reviewed_at",
)


def organization_zone(organization):
    try:
        return ZoneInfo(organization.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationError({"date": "Configure a valid organization timezone first."}) from exc


def day_bounds(day, zone):
    try:
        next_day = day + timedelta(days=1)
    except OverflowError as exc:
        raise ValidationError({"date": "Choose a valid reporting date."}) from exc
    return datetime.combine(day, time.min, zone), datetime.combine(next_day, time.min, zone)


def annotate_movements(sessions):
    mpesa = (
        Payment.objects.filter(
            sale__cash_session_id=OuterRef("pk"),
            sale__status=Sale.Status.COMPLETED,
            method=Payment.Method.MPESA,
            status=Payment.Status.COMPLETED,
        )
        .order_by()
        .values("sale__cash_session_id")
        .annotate(total=Sum("amount"))
        .values("total")
    )
    return sessions.annotate(
        **{
            key: Coalesce(
                Sum("movements__amount", filter=condition),
                Value(Decimal("0.00")),
                output_field=DecimalField(max_digits=18, decimal_places=2),
            )
            for key, condition in MOVEMENT_FILTERS.items()
        },
        direct_cards=Coalesce(
            Subquery(
                Payment.objects.filter(
                    sale__cash_session_id=OuterRef("pk"),
                    sale__status="COMPLETED",
                    method="CARD",
                    status="COMPLETED",
                )
                .order_by()
                .values("sale__cash_session_id")
                .annotate(total=Sum("amount"))
                .values("total")
            ),
            Value(Decimal("0.00")),
            output_field=DecimalField(max_digits=18, decimal_places=2),
        ),
        mpesa_total=Coalesce(
            Subquery(mpesa),
            Value(Decimal("0.00")),
            output_field=DecimalField(max_digits=18, decimal_places=2),
        ),
    )


def session_row(session):
    zone = organization_zone(session.organization)
    fields = {
        key: getattr(session, key) for key in (*MONEY_FIELDS, *MOVEMENT_FILTERS, *MPESA_FIELDS)
    }
    fields["cash_sales"] -= fields["card_total"]
    fields["card_total"] += getattr(session, "direct_cards", Decimal(0))
    for key in (*MOVEMENT_FILTERS, *MPESA_FIELDS):
        fields[key] = fields[key].quantize(Decimal("0.01"))
    return {
        "session_id": str(session.pk),
        "branch": session.branch.name,
        "till": session.till.name,
        "opened_by": session.opened_by.get_username(),
        "closed_by": session.closed_by.get_username() if session.closed_by_id else "",
        "opened_at": session.created_at.astimezone(zone).isoformat(),
        "closed_at": session.closed_at.astimezone(zone).isoformat(),
        "currency": session.organization.currency,
        **{key: str(value) if value is not None else "" for key, value in fields.items()},
        "reviewed_by": session.reviewed_by.get_username() if session.reviewed_by_id else "",
        "reviewed_at": session.reviewed_at.astimezone(zone).isoformat()
        if session.reviewed_at
        else "",
    }


def report_summary(sessions):
    keys = (*MONEY_FIELDS, *MOVEMENT_FILTERS, *MPESA_FIELDS)
    totals = sessions.aggregate(**{f"total_{key}": Sum(key) for key in keys})
    values = {key: totals[f"total_{key}"] or Decimal("0.00") for key in keys}
    values["cash_sales"] -= values["card_total"]
    if "direct_cards" in sessions.query.annotations:
        values["card_total"] += sessions.aggregate(cards=Sum("direct_cards"))["cards"] or Decimal(0)
    return {key: str(value.quantize(Decimal("0.01"))) for key, value in values.items()}


def spreadsheet_text(value):
    value = str(value)
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def csv_rows(sessions):
    class Echo:
        def write(self, value):
            return value

    writer = csv.DictWriter(Echo(), fieldnames=COLUMNS)
    yield writer.writeheader()
    for session in sessions.iterator(chunk_size=100):
        row = session_row(session)
        for key in ("branch", "till", "opened_by", "closed_by", "reviewed_by"):
            row[key] = spreadsheet_text(row[key])
        yield writer.writerow(row)
