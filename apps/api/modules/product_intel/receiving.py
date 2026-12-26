"""Scan-to-GRN integration using the existing purchasing and inventory domains."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from modules.accounts.permissions import user_has_permission_at_branch
from modules.branches.models import Branch
from modules.core.audit import record_audit
from modules.organizations.models import Organization
from modules.purchasing.models import (
    GoodsReceivedLine,
    GoodsReceivedNote,
    PurchaseOrder,
    Supplier,
)
from modules.purchasing.services import next_grn_number, post_goods_received_note

from .lookup import local_product_matches
from .models import ReceiptScanRecord
from .registration import assert_branch_access


class ProductNotFoundForReceipt(Exception):
    pass


def _hash(data: dict) -> str:
    values = {key: value for key, value in data.items() if key != "client_key"}
    return hashlib.sha256(
        json.dumps(values, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


def _owned(model, value, organization, field: str):
    if value in (None, ""):
        return None
    row = model.objects.filter(pk=value, organization=organization).first()
    if row is None:
        raise ValidationError({field: "Choose a row from this organization."})
    return row


def _assert_receiving_access(actor, branch, *, existing_draft: bool) -> None:
    if getattr(actor, "is_superuser", False):
        return
    allowed = set(actor.branch_access.values_list("branch_id", flat=True))
    if allowed and branch.pk not in allowed:
        raise PermissionDenied("You are not posted to this branch.")
    codes = ("purchases.create", "purchases.receive") if existing_draft else ("purchases.create",)
    if not any(user_has_permission_at_branch(actor, code, branch.pk) for code in codes):
        raise PermissionDenied("You do not have receiving permission at this branch.")


def _find_product(organization, data):
    matches = local_product_matches(organization, data["barcode"], data.get("barcode_format", ""))
    if not matches:
        raise ProductNotFoundForReceipt(data["barcode"])
    if len(matches) > 1:
        raise ValidationError(
            {"barcode": "Multiple products match this code; resolve the duplicate first."}
        )
    return matches[0]


def _find_po_line(order, product):
    if order is None:
        return None
    line = order.lines.filter(product=product).first()
    if line is None:
        raise ValidationError(
            {"barcode": f"{product.name} is not on purchase order {order.number}."}
        )
    return line


@transaction.atomic
def scan_to_receipt(*, organization, actor, data: dict, request=None):
    """Add one operator-confirmed scan to a draft GRN, without moving stock."""
    if not getattr(actor, "is_superuser", False) and actor.organization_id != organization.pk:
        raise PermissionDenied("The receipt belongs to another organization.")
    # Serialize scan-key checks, draft selection and GRN number allocation in
    # one tenant lock. The unique constraints remain the final race guard.
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    branch = _owned(Branch, data.get("branch"), organization, "branch")
    if branch is None or not branch.is_active:
        raise ValidationError({"branch": "Choose an active branch from this organization."})
    _assert_receiving_access(actor, branch, existing_draft=bool(data.get("grn")))
    product = _find_product(organization, data)
    fingerprint = _hash(data)
    client_key = data.get("client_key")

    if client_key is not None:
        scan_record = (
            ReceiptScanRecord.objects.filter(organization=organization, client_key=client_key)
            .select_related("grn")
            .first()
        )
        if scan_record is not None:
            if scan_record.payload_hash != fingerprint:
                raise ValidationError(
                    {"client_key": "This scan key was already used for different data."}
                )
            if data.get("grn") and str(scan_record.grn_id) != str(data["grn"]):
                raise ValidationError({"client_key": "This scan key belongs to another receipt."})
            return scan_record.grn, False
        # Compatibility with the first-scan header key written by older
        # clients; all new scans also get a ReceiptScanRecord below.
        existing = (
            GoodsReceivedNote.objects.filter(organization=organization, idempotency_key=client_key)
            .select_related("branch", "purchase_order", "supplier")
            .first()
        )
        if existing is not None:
            if existing.scan_payload_hash != fingerprint:
                raise ValidationError(
                    {"client_key": "This scan key was already used for different data."}
                )
            return existing, False

    order = _owned(PurchaseOrder, data.get("purchase_order"), organization, "purchase_order")
    supplier = _owned(Supplier, data.get("supplier"), organization, "supplier")
    grn = None
    if data.get("grn"):
        grn = (
            GoodsReceivedNote.objects.select_for_update()
            .filter(pk=data["grn"], organization=organization, branch=branch)
            .first()
        )
        if grn is None:
            raise ValidationError({"grn": "Choose a draft receipt from this branch."})
        if grn.status != GoodsReceivedNote.Status.DRAFT:
            raise ValidationError({"grn": "Only a draft receipt can accept scans."})
        order = grn.purchase_order
        supplier = grn.supplier
    elif order is not None:
        if order.branch_id != branch.pk:
            raise ValidationError({"purchase_order": "The order belongs to another branch."})
        if order.status not in {
            PurchaseOrder.Status.APPROVED,
            PurchaseOrder.Status.PARTIALLY_RECEIVED,
        }:
            raise ValidationError({"purchase_order": "The order is not approved for receiving."})
        supplier = order.supplier
        # A client will normally send the returned GRN id on subsequent scans.
        # This fallback also recovers a draft after a lost response when the
        # same delivery references are supplied.
        grn = (
            GoodsReceivedNote.objects.select_for_update()
            .filter(
                organization=organization,
                branch=branch,
                purchase_order=order,
                status=GoodsReceivedNote.Status.DRAFT,
                delivery_note=data.get("delivery_note", ""),
                invoice_reference=data.get("invoice_reference", ""),
                received_by=actor,
            )
            .order_by("-created_at")
            .first()
        )
    else:
        if supplier is None:
            raise ValidationError({"supplier": "Choose a supplier for non-PO receiving."})
        grn = (
            GoodsReceivedNote.objects.select_for_update()
            .filter(
                organization=organization,
                branch=branch,
                purchase_order__isnull=True,
                supplier=supplier,
                status=GoodsReceivedNote.Status.DRAFT,
                delivery_note=data.get("delivery_note", ""),
                invoice_reference=data.get("invoice_reference", ""),
                received_by=actor,
            )
            .order_by("-created_at")
            .first()
        )

    created = grn is None
    if created:
        grn = GoodsReceivedNote.objects.create(
            organization=organization,
            branch=branch,
            supplier=supplier,
            purchase_order=order,
            number=next_grn_number(organization),
            delivery_note=data.get("delivery_note", ""),
            invoice_reference=data.get("invoice_reference", ""),
            idempotency_key=client_key,
            scan_payload_hash=fingerprint,
            received_date=timezone.localdate(),
            received_by=actor,
            notes=data.get("notes", ""),
        )
    elif client_key is not None:
        # A new scan in an existing session gets its own idempotency key. The
        # GRN header keeps the first key; subsequent keys are represented by
        # the line's client event UUID in the scanner transport and by the
        # line update lock here.
        if grn.idempotency_key == client_key and grn.scan_payload_hash != fingerprint:
            raise ValidationError(
                {"client_key": "This scan key was already used for different data."}
            )

    po_line = _find_po_line(order, product)
    accepted = Decimal(data["quantity_received"])
    damaged = Decimal(data.get("quantity_damaged") or 0)
    rejected = Decimal(data.get("quantity_rejected") or 0)
    units_per_pack = Decimal(data.get("units_per_pack") or 1)
    scanned_quantity = Decimal(data["scanned_quantity"])
    pack_type = data.get("pack_type", "UNIT")
    line = None
    if po_line is not None:
        line = grn.lines.select_for_update().filter(purchase_order_line=po_line).first()
    else:
        line = (
            grn.lines.select_for_update()
            .filter(product=product, purchase_order_line__isnull=True)
            .first()
        )

    if line is not None:
        if Decimal(line.units_per_pack) != units_per_pack or line.pack_type != pack_type:
            raise ValidationError(
                {"units_per_pack": "Use a separate receipt for a different pack conversion."}
            )
        new_accepted = Decimal(line.quantity_received) + accepted
        if po_line is not None and new_accepted > po_line.quantity_outstanding:
            raise ValidationError(
                {"quantity": "The draft exceeds the outstanding purchase-order quantity."}
            )
        line.quantity_received = new_accepted
        line.quantity_damaged = Decimal(line.quantity_damaged) + damaged
        line.quantity_rejected = Decimal(line.quantity_rejected) + rejected
        line.scanned_quantity = Decimal(line.scanned_quantity or 0) + scanned_quantity
        line.source_barcode = data["barcode"]
        if data.get("unit_cost") is not None:
            line.unit_cost = data["unit_cost"]
        if data.get("batch_number"):
            line.batch_number = data["batch_number"]
        if data.get("expiry_date"):
            line.expiry_date = data["expiry_date"]
        line.save(
            update_fields=[
                "quantity_received",
                "quantity_damaged",
                "quantity_rejected",
                "scanned_quantity",
                "source_barcode",
                "unit_cost",
                "batch_number",
                "expiry_date",
                "updated_at",
            ]
        )
    else:
        if po_line is not None and accepted > po_line.quantity_outstanding:
            raise ValidationError(
                {"quantity": "The scan exceeds the outstanding purchase-order quantity."}
            )
        unit_cost = data.get("unit_cost")
        if unit_cost is None:
            unit_cost = po_line.unit_cost if po_line is not None else product.cost_price
        line = GoodsReceivedLine.objects.create(
            grn=grn,
            purchase_order_line=po_line,
            product=product,
            ordered_quantity=po_line.quantity
            if po_line is not None
            else accepted + damaged + rejected,
            previously_received=po_line.quantity_received if po_line is not None else Decimal("0"),
            quantity_received=accepted,
            unit_cost=unit_cost,
            batch_number=data.get("batch_number", ""),
            expiry_date=data.get("expiry_date"),
            pack_type=pack_type,
            scanned_quantity=scanned_quantity,
            units_per_pack=units_per_pack,
            quantity_damaged=damaged,
            quantity_rejected=rejected,
            source_barcode=data["barcode"],
        )
    grn.save(update_fields=["updated_at"])
    if client_key is not None:
        ReceiptScanRecord.objects.create(
            organization=organization,
            grn=grn,
            line=line,
            client_key=client_key,
            payload_hash=fingerprint,
            created_by=actor if getattr(actor, "is_authenticated", False) else None,
        )
    record_audit(
        action="grn.scan_added",
        entity_type="goods_received_note",
        entity_id=grn.pk,
        actor=actor,
        request=request,
        branch=branch,
        after={
            "line": str(line.pk),
            "product": str(product.pk),
            "barcode": data["barcode"],
            "accepted_quantity": str(accepted),
            "damaged": str(damaged),
            "rejected": str(rejected),
            "pack_type": pack_type,
            "units_per_pack": str(units_per_pack),
            "stock_changed": False,
        },
    )
    return grn, created


@transaction.atomic
def confirm_receipt(*, organization, actor, grn_id, client_key=None, request=None):
    """Post a draft through the shared GRN service, idempotently on retry."""
    if not getattr(actor, "is_superuser", False) and actor.organization_id != organization.pk:
        raise PermissionDenied("The receipt belongs to another organization.")
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    grn = (
        GoodsReceivedNote.objects.select_for_update()
        .filter(pk=grn_id, organization=organization)
        .select_related("branch")
        .first()
    )
    if grn is None:
        raise ValidationError({"grn": "Receipt not found."})
    assert_branch_access(actor, grn.branch, "purchases.receive")
    if client_key is not None:
        existing = (
            GoodsReceivedNote.objects.filter(organization=organization, confirmation_key=client_key)
            .exclude(pk=grn.pk)
            .first()
        )
        if existing is not None:
            raise ValidationError(
                {"client_key": "This confirmation key belongs to another receipt."}
            )
    if grn.status == GoodsReceivedNote.Status.POSTED:
        # A retry is idempotent only for the key that actually confirmed this
        # note. A new key must not turn an arbitrary repeated post into a
        # successful-looking confirmation.
        if client_key is not None and grn.confirmation_key != client_key:
            raise ValidationError(
                {"client_key": "This receipt was confirmed with a different key."}
            )
        return grn, False
    if client_key is not None:
        grn.confirmation_key = client_key
        grn.save(update_fields=["confirmation_key", "updated_at"])
    grn, created = post_goods_received_note(
        grn_id=grn.pk,
        organization=organization,
        actor=actor,
        request=request,
        idempotent=True,
    )
    return grn, created
