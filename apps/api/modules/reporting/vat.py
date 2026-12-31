"""Internal VAT ledger. Nothing here creates or transmits fiscal invoices."""

from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Sum
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from modules.branches.models import Branch
from modules.core.audit import record_audit
from modules.sales.models import Sale, SaleItem, SaleReturnLine
from modules.sales.settlement import fully_paid_sales

from .vat_export import download
from .views import money


class Profile(serializers.Serializer):
    tax_pin = serializers.RegexField(r"^[A-Z][0-9]{9}[A-Z]$", allow_blank=True)
    vat_registered = serializers.BooleanField(allow_null=True)


class Period(serializers.Serializer):
    date = serializers.DateField()
    interval = serializers.ChoiceField(choices=["day", "month"])
    branch = serializers.UUIDField(required=False)
    page = serializers.IntegerField(default=1, min_value=1, max_value=1000000)
    export = serializers.ChoiceField(choices=["csv", "xlsx"], required=False)


def access(view):
    user = view.request.user
    org = user.organization
    if not org:
        raise PermissionDenied("Use a business account.")
    grants = user.user_roles.filter(
        role__is_system=True,
        role__name__in=["ADMIN", "SUPER_ADMIN", "ACCOUNTANT"],
        role__permissions__code="reports.view",
    )
    if not grants.exists() and not user.is_superuser:
        raise PermissionDenied("Administrator or accountant access required.")
    ids = view.report_branch_ids
    if not user.is_superuser and not grants.filter(branch=None).exists():
        allowed = set(grants.values_list("branch_id", flat=True))
        ids = allowed if ids is None else allowed & ids
    return org, ids


@transaction.atomic
def update_profile(view, request):
    org, ids = access(view)
    if ids is not None:
        raise PermissionDenied("Business-wide access required.")
    form = Profile(data=request.data)
    form.is_valid(raise_exception=True)
    org = type(org).objects.select_for_update().get(pk=org.pk)
    before = Profile(org).data
    org.tax_pin = form.validated_data["tax_pin"]
    org.vat_registered = form.validated_data["vat_registered"]
    org.save(update_fields=["tax_pin", "vat_registered"])
    record_audit(
        action="tax.profile_updated",
        entity_type="organization",
        entity_id=org.pk,
        actor=request.user,
        request=request,
        before=before,
        after=Profile(org).data,
    )
    return Response(Profile(org).data)


def category(name, rate):
    if rate is None:
        return "Unclassified"
    if rate > 0:
        return "Standard-rated"
    if name.strip().casefold() in {"exempt", "vat exempt", "vat-exempt", "exempt sales"}:
        return "Exempt"
    if name.strip().casefold() in {
        "zero rated",
        "zero-rated",
        "zero",
        "vat 0%",
        "0%",
        "zero rated vat",
        "zero-rated vat",
    }:
        return "Zero-rated"
    return "Unclassified"


def vat_report(view, request):
    org, ids = access(view)
    form = Period(data=request.query_params)
    form.is_valid(raise_exception=True)
    args = form.validated_data
    day = args["date"]
    if not 1900 <= day.year <= 9998:
        raise ValidationError("Invalid year.")
    if args["interval"] == "month":
        day = day.replace(day=1)
        end = (day + timedelta(days=32)).replace(day=1)
    else:
        end = day + timedelta(days=1)
    zone = ZoneInfo("Africa/Nairobi")
    start, stop = [datetime.combine(d, time.min, zone) for d in (day, end)]
    branches = Branch.objects.filter(organization=org)
    if ids is not None:
        branches = branches.filter(pk__in=ids)
    options = list(branches.order_by("name").values("id", "name"))
    selected = args.get("branch")
    if selected and not any(b["id"] == selected for b in options):
        raise PermissionDenied("Unavailable branch.")
    eligible = fully_paid_sales(Sale.objects.filter(organization=org))
    if selected or ids is not None:
        eligible = eligible.filter(branch_id__in=[selected] if selected else ids)
    sales = eligible.filter(created_at__gte=start, created_at__lt=stop)
    ledger = defaultdict(lambda: [Decimal("0.00")] * 4)
    lines = (
        SaleItem.objects.filter(sale__in=sales)
        .values("sale__branch_id", "tax_rate_name", "tax_rate_percent")
        .annotate(base=Sum("subtotal"), vat=Sum("tax_amount"))
    )
    for line in lines:
        row = ledger[line["sale__branch_id"], line["tax_rate_name"], line["tax_rate_percent"]]
        row[0] += line["base"]
        row[1] += line["vat"]
    returns = SaleReturnLine.objects.filter(
        sale_return__sale__in=eligible,
        sale_return__organization=org,
        sale_return__status="COMPLETED",
        sale_return__completed_at__gte=start,
        sale_return__completed_at__lt=stop,
    ).select_related("sale_item", "sale_return")
    for line in returns.iterator():
        item = line.sale_item
        remaining = line.original_quantity - line.already_returned
        vat = money(item.tax_amount * remaining / line.original_quantity) - money(
            item.tax_amount * (remaining - line.quantity) / line.original_quantity
        )
        row = ledger[line.sale_return.branch_id, item.tax_rate_name, item.tax_rate_percent]
        row[2] += line.line_amount - vat
        row[3] += vat
    names = {b["id"]: b["name"] for b in options}
    rows = []
    for (branch, name, rate), (base, vat, refund, credit) in ledger.items():
        rows.append(
            {
                "branch": names.get(branch, "Unassigned"),
                "category": category(name, rate),
                "band": name or "—",
                "rate": rate,
                "sales": base,
                "collected": vat,
                "returns": refund,
                "refunded": credit,
                "net": vat - credit,
            }
        )
    rows.sort(key=lambda r: (r["branch"], r["category"], r["band"]))
    if args.get("export"):
        return download(rows, args["export"], day, end - timedelta(days=1), org.currency)
    offset = (args["page"] - 1) * 25
    invoices = list(
        sales.order_by("-created_at", "-pk").values(
            "sale_number",
            "created_at",
            "etims_invoices__status",
            "etims_invoices__uin",
            "etims_invoices__submission_status",
            "etims_invoices__submitted_at",
            "etims_invoices__verification_qr",
        )[offset : offset + 26]
    )
    documents = [
        {k.removeprefix("etims_invoices__"): v for k, v in invoice.items()}
        for invoice in invoices[:25]
    ]
    return Response(
        {
            "rows": rows,
            "branches": options,
            "currency": org.currency,
            "profile": Profile(org).data,
            "editable": ids is None,
            "documents": documents,
            "more": len(invoices) > 25,
            "rates": list(org.tax_rates.values("name", "rate", "is_inclusive")),
        },
        headers={"Cache-Control": "no-store"},
    )
