"""Durable cashier baskets, separate from sales, payments and stock movements."""

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from modules.accounts.stations import station
from modules.branches.models import Branch
from modules.catalog.models import Product
from modules.organizations.models import BusinessUnit

from .models import HeldBasket


class Line(serializers.Serializer):
    id = serializers.UUIDField()
    barcode = serializers.CharField(max_length=256)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=3)

    def validate_quantity(self, value):
        if value <= 0:
            raise ValidationError("Quantity must be positive.")
        return value


class BasketRequest(serializers.Serializer):
    branch = serializers.UUIDField()
    unit = serializers.UUIDField(required=False, allow_null=True)
    recall = serializers.UUIDField(required=False)
    save = serializers.UUIDField(required=False)
    lines = Line(many=True, required=False, allow_empty=False, max_length=2000)
    history = serializers.BooleanField(default=False)
    offset = serializers.IntegerField(default=0, min_value=0)


def snapshot(row):
    return {
        "id": str(row.pk),
        "at": int(row.created_at.timestamp() * 1000),
        "lines": row.lines,
        "recalled": row.recalled_at is not None,
    }


@transaction.atomic
def handle_baskets(view, request):
    user = request.user
    org = user.organization_id
    if not org:
        raise PermissionDenied("Select an organization.")
    reading = request.method in ("GET", "HEAD")
    serializer = BasketRequest(data=request.query_params if reading else request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    branch = get_object_or_404(
        Branch, pk=data["branch"], organization_id=org, is_active=True
    )
    view.assert_branch_access(branch.pk)
    view.assert_branch_permissions(branch.pk)
    unit = data.get("unit")
    if unit:
        get_object_or_404(
            BusinessUnit, pk=unit, branch=branch, organization_id=org, is_active=True
        )
    employee = station(user)
    if employee and (employee.branch_id != branch.pk or employee.assigned_unit_id != unit):
        raise PermissionDenied("Check your assigned department.")
    rows = HeldBasket.objects.filter(cashier=user, branch=branch, business_unit_id=unit)
    active = rows.filter(recalled_at__isnull=True)
    if reading:
        if data["history"]:
            start = data["offset"]
            page = list(rows.exclude(recalled_at=None)[start:start + 51])
            return Response({"results": list(map(snapshot, page[:50])), "more": len(page) > 50})
        return Response({"results": list(map(snapshot, active))})

    lines = data.get("lines", [])
    if bool(lines) != bool(data.get("save")) or not (lines or data.get("recall")):
        raise ValidationError("Supply a basket to hold or recall.")
    if data.get("recall"):
        # A second register cannot resume an already claimed basket.
        claimed = active.select_for_update().filter(pk=data["recall"]).first()
        if not claimed:
            return Response({"detail": "Basket is no longer held. Refresh held sales."}, status=409)
        claimed.recalled_at = timezone.now()
        claimed.save(update_fields=["recalled_at", "updated_at"])
    if lines:
        ids = [line["id"] for line in lines]
        products = Product.objects.filter(organization_id=org).in_bulk(ids)
        if len(products) != len(ids):
            raise ValidationError("Missing or duplicate basket product.")
        saved_lines = [
            {
                "id": str(line["id"]),
                "name": products[line["id"]].name,
                "barcode": line["barcode"],
                "quantity": float(line["quantity"]),
            }
            for line in lines
        ]
        # Retrying a lost response must not create another copy or overwrite a hold.
        row, created = HeldBasket.objects.get_or_create(
            pk=data["save"],
            defaults={
                "cashier": user,
                "branch": branch,
                "business_unit_id": unit,
                "lines": saved_lines,
            },
        )
        if not created and (
            row.cashier_id != user.pk or row.branch_id != branch.pk
            or row.business_unit_id != unit or row.lines != saved_lines
            or row.recalled_at or data.get("recall")
        ):
            raise ValidationError("Basket ID conflict. Refresh held sales.")
    return Response({"results": list(map(snapshot, active))})
