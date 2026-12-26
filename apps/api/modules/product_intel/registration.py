"""Transactional product registration shared by single and bulk workflows."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from modules.accounts.permissions import user_has_permission, user_has_permission_at_branch
from modules.branches.models import Branch
from modules.catalog.models import Brand, Category, Product, ProductBarcode, TaxRate, Unit
from modules.core.audit import record_audit
from modules.inventory.models import InventoryMovement
from modules.inventory.services import apply_stock_movement
from modules.organizations.models import Organization
from modules.purchasing.models import Supplier

from .lookup import clean_metadata, local_product_matches
from .models import ProductRegistrationRecord, ProductSupplierPreference
from .sku import allocate_sku, register_product_sku


class ProductAlreadyExists(Exception):
    def __init__(self, product):
        super().__init__("This barcode is already assigned to a product.")
        self.product = product


def _payload_hash(data: dict) -> str:
    values = {key: value for key, value in data.items() if key not in {"client_key", "metadata"}}
    encoded = json.dumps(values, sort_keys=True, default=str, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _owned_row(model, value, organization, field: str):
    if value in (None, ""):
        return None
    row = model.objects.filter(pk=value, organization=organization).first()
    if row is None:
        raise ValidationError({field: "Choose a row from this organization."})
    return row


def assert_branch_access(actor, branch, permission: str) -> None:
    if getattr(actor, "is_superuser", False):
        return
    if branch is None:
        # A grant at one branch must not become an unscoped organization-wide
        # write merely because the optional branch was omitted.
        if not user_has_permission_at_branch(actor, permission, None):
            raise PermissionDenied(
                "Choose an authorized branch, or use an organization-wide grant."
            )
        return
    allowed = set(actor.branch_access.values_list("branch_id", flat=True))
    if allowed and branch.pk not in allowed:
        raise PermissionDenied("You are not posted to this branch.")
    if not user_has_permission_at_branch(actor, permission, branch.pk):
        raise PermissionDenied("You do not have that permission at this branch.")


def _supplier(*, organization, actor, data, branch):
    supplier = _owned_row(Supplier, data.get("supplier"), organization, "supplier")
    name = str(data.get("supplier_name") or "").strip()
    if supplier is not None or not name:
        return supplier
    if not getattr(actor, "is_superuser", False) and not (
        user_has_permission(actor, "purchases.create")
        or (
            branch is not None
            and user_has_permission_at_branch(actor, "purchases.create", branch.pk)
        )
    ):
        raise PermissionDenied("Creating a supplier requires purchases.create.")
    supplier = Supplier.objects.filter(
        organization=organization, name__iexact=name, deleted_at__isnull=True
    ).first()
    if supplier is None:
        supplier = Supplier.objects.create(organization=organization, name=name)
        record_audit(
            action="supplier.created",
            entity_type="supplier",
            entity_id=supplier.pk,
            actor=actor,
            branch=branch,
            after={"name": supplier.name, "source": "product_registration"},
        )
    return supplier


@transaction.atomic
def register_product(
    *, organization, actor, data: dict, request=None, branch=None
) -> tuple[Product, bool]:
    """Register one operator-confirmed product and its optional opening stock.

    ``data`` comes from ``ProductRegistrationSerializer``. In particular,
    ``opening_quantity`` is never read from lookup metadata and the product's
    transitional stock column always starts at zero; only the inventory service
    may move it after the operator confirms.
    """
    if not getattr(actor, "is_superuser", False) and actor.organization_id != organization.pk:
        raise PermissionDenied("The product belongs to another organization.")
    # Lock before the duplicate check, not only before SKU allocation. Two
    # equivalent UPC/EAN registrations therefore cannot both pass the check
    # and then wait to create different raw barcode rows.
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    branch = branch or _owned_row(Branch, data.get("branch"), organization, "branch")
    if branch is not None and branch.organization_id != organization.pk:
        raise ValidationError({"branch": "Choose a branch from this organization."})
    # Authorize the original request and every retry before returning an
    # existing record; a revoked or branch-limited grant must not be bypassed
    # by replaying a known idempotency key.
    assert_branch_access(actor, branch, "products.create")

    client_key = data.get("client_key")
    fingerprint = _payload_hash(data)
    if client_key is not None:
        existing = (
            ProductRegistrationRecord.objects.filter(
                organization=organization, client_key=client_key
            )
            .select_related("product")
            .first()
        )
        if existing is not None:
            if existing.payload_hash != fingerprint:
                raise ValidationError(
                    {"client_key": "This registration key was already used for different data."}
                )
            return existing.product, False

    matches = local_product_matches(organization, data["barcode"], data.get("barcode_format", ""))
    if len(matches) > 1:
        raise ValidationError(
            {"barcode": "Multiple products match this barcode; resolve the duplicate first."}
        )
    if matches:
        raise ProductAlreadyExists(matches[0])

    category = _owned_row(Category, data.get("category"), organization, "category")
    brand = _owned_row(Brand, data.get("brand"), organization, "brand")
    unit = _owned_row(Unit, data.get("unit"), organization, "unit")
    tax_rate = _owned_row(TaxRate, data.get("tax_rate"), organization, "tax_rate")
    if data.get("sale_by_weight") and (unit is None or not unit.allows_fraction):
        raise ValidationError(
            {"unit": "Weighted products require a unit that allows fractional quantities."}
        )
    supplier = _supplier(organization=organization, actor=actor, data=data, branch=branch)

    sku = allocate_sku(
        organization=organization,
        name=data["name"],
        pack_size=data.get("pack_size", ""),
        requested_sku=data.get("sku", ""),
    )
    product = Product.objects.create(
        organization=organization,
        name=data["name"],
        sku=sku,
        category=category,
        brand=brand,
        unit=unit,
        tax_rate=tax_rate,
        price=data["price"],
        cost_price=data["cost_price"],
        low_stock_threshold=data.get("low_stock_threshold", 10),
        track_inventory=data.get("track_inventory", True),
        is_active=data.get("is_active", True),
        sale_by_weight=data.get("sale_by_weight", False),
        weighted_barcode_code=data.get("weighted_barcode_code", ""),
        stock_level=0,
    )
    # Store the cleaned original symbology value, not an invented GTIN. The
    # candidate lookup handles equivalent UPC/EAN representations.
    ProductBarcode.objects.create(
        organization=organization,
        product=product,
        barcode=data["barcode"],
        is_primary=True,
    )
    register_product_sku(product=product, sku=sku)
    metadata = clean_metadata(data.get("metadata") or {})
    record = ProductRegistrationRecord.objects.create(
        organization=organization,
        product=product,
        barcode=data["barcode"],
        client_key=client_key,
        source=str(data.get("source") or "manual")[:32],
        provider=str(data.get("provider") or "")[:64],
        attribution=str(data.get("attribution") or "")[:255],
        metadata=metadata,
        payload_hash=fingerprint,
        created_by=actor if getattr(actor, "is_authenticated", False) else None,
    )
    if supplier is not None:
        ProductSupplierPreference.objects.create(
            organization=organization, product=product, supplier=supplier, is_preferred=True
        )

    opening_quantity = Decimal(data.get("opening_quantity") or "0")
    if opening_quantity:
        if branch is None:
            raise ValidationError({"branch": "Opening stock requires a branch."})
        if not getattr(actor, "is_superuser", False) and not user_has_permission_at_branch(
            actor, "inventory.adjust", branch.pk
        ):
            raise PermissionDenied("Opening stock requires inventory.adjust at this branch.")
        apply_stock_movement(
            product=product,
            quantity=opening_quantity,
            movement_type=InventoryMovement.MovementType.OPENING_BALANCE,
            organization=organization,
            branch=branch,
            reference_type="product_registration",
            reference_id=record.pk,
            actor=actor,
            unit_cost=product.cost_price,
            notes=f"Opening stock confirmed during registration of {product.sku}",
            request=request,
        )

    record_audit(
        action="product.registered",
        entity_type="product",
        entity_id=product.pk,
        actor=actor,
        request=request,
        branch=branch,
        after={
            "name": product.name,
            "sku": product.sku,
            "barcode": data["barcode"],
            "price": str(product.price),
            "cost_price": str(product.cost_price),
            "opening_quantity": str(opening_quantity),
            "source": record.source,
            "provider": record.provider,
            "attribution": record.attribution,
        },
    )
    return product, True


def registration_warnings(data: dict) -> list[str]:
    """Warnings are visible but do not silently change operator values."""
    warnings = []
    try:
        price = Decimal(str(data.get("price", "0")))
        cost = Decimal(str(data.get("cost_price", "0")))
        if price < cost:
            warnings.append("Selling price is below cost price; confirm the margin before saving.")
    except (TypeError, ValueError, ArithmeticError):
        warnings.append("Check the selling price and cost price.")
    return warnings
