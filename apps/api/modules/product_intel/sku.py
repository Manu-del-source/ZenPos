"""Automatic, tenant-unique SKU allocation.

The organization row is locked for the short allocation transaction. That
serializes both sequence-based and manually supplied SKUs on PostgreSQL, while
the registry's unique constraint remains the final guard against a race or a
bug in a caller. A SKU is issued once and is never derived again on rename.
"""

from __future__ import annotations

import re
import unicodedata

from django.db import transaction
from rest_framework.exceptions import ValidationError

from modules.catalog.models import Product
from modules.organizations.models import Organization

from .models import ProductSkuRegistry, ProductSkuSequence

_SKU_RE = re.compile(r"^[A-Z0-9][A-Z0-9._/-]{0,63}$")


def _ascii(value) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return normalized.encode("ascii", "ignore").decode("ascii").upper()


def sku_prefix(name: str, pack_size: str = "") -> str:
    """Build a readable prefix from the name and an explicitly supplied pack.

    Pack text is only a labeling aid; it is never inferred from a barcode or
    from an external provider and is never used as stock/unit metadata.
    """
    words = re.findall(r"[A-Z0-9]+", _ascii(name))
    first = (words[0] if words else "ITEM")[:3].ljust(3, "X")
    pack = re.sub(r"[^A-Z0-9]", "", _ascii(pack_size))[:8]
    return f"{first}-{pack}" if pack else first


def normalize_manual_sku(value: str) -> str:
    sku = _ascii(value).strip().replace(" ", "-")
    if not sku:
        raise ValidationError({"sku": "Enter a SKU or leave it blank for automatic generation."})
    if not _SKU_RE.match(sku):
        raise ValidationError(
            {"sku": "Use 1-64 letters, numbers, dots, underscores, slashes or hyphens."}
        )
    return sku


def _sku_exists(organization, sku: str, *, exclude_product_id=None) -> bool:
    products = Product.all_objects.filter(organization=organization, sku__iexact=sku)
    if exclude_product_id is not None:
        products = products.exclude(pk=exclude_product_id)
    return (
        products.exists()
        or ProductSkuRegistry.objects.filter(organization=organization, sku__iexact=sku)
        .exclude(product_id=exclude_product_id)
        .exists()
    )


@transaction.atomic
def allocate_sku(*, organization, name: str, pack_size: str = "", requested_sku: str = "") -> str:
    """Reserve and return an unused SKU inside the caller's transaction.

    The caller must create the product and its :class:`ProductSkuRegistry` row
    before committing. If that transaction rolls back, the sequence allocation
    rolls back too; gaps are harmless and preferable to duplicate identity.
    """
    # Lock the tenant, not a catalogue table: this also covers manual SKUs and
    # avoids a race between two different prefixes choosing the same manual
    # value. The lock is held only until the surrounding registration commits.
    organization = Organization.objects.select_for_update().get(pk=organization.pk)
    if requested_sku and str(requested_sku).strip():
        sku = normalize_manual_sku(requested_sku)
        if _sku_exists(organization, sku):
            raise ValidationError({"sku": "That SKU is already used in this organization."})
        return sku

    prefix = sku_prefix(name, pack_size)
    sequence, _ = ProductSkuSequence.objects.select_for_update().get_or_create(
        organization=organization, prefix=prefix, defaults={"next_number": 1}
    )
    number = sequence.next_number
    while True:
        sku = f"{prefix}-{number:04d}"
        if len(sku) <= 64 and not _sku_exists(organization, sku):
            sequence.next_number = number + 1
            sequence.save(update_fields=["next_number", "updated_at"])
            return sku
        number += 1
        if number > 99999999:
            raise ValidationError({"sku": "The automatic SKU sequence is exhausted."})


def register_product_sku(*, product, sku: str) -> ProductSkuRegistry:
    """Write the uniqueness registry row for a newly registered product."""
    return ProductSkuRegistry.objects.create(
        organization=product.organization, product=product, sku=sku
    )


def backfill_registry() -> tuple[int, int]:
    """Backfill unambiguous legacy SKUs without changing any product row.

    Returns ``(registered, skipped)``. Duplicate legacy values are skipped and
    can be cleaned up by an operator later; no automatic rename is performed.
    """
    registered = 0
    skipped = 0
    products = Product.all_objects.exclude(sku="").order_by("organization_id", "sku", "created_at")
    seen = set()
    duplicates = set()
    for product in products.iterator():
        key = (product.organization_id, product.sku.casefold())
        if key in seen:
            duplicates.add(key)
        seen.add(key)
    for product in products.iterator():
        key = (product.organization_id, product.sku.casefold())
        if key in duplicates:
            skipped += 1
            continue
        _, created = ProductSkuRegistry.objects.get_or_create(
            product=product,
            defaults={"organization_id": product.organization_id, "sku": product.sku},
        )
        registered += int(created)
    return registered, skipped
