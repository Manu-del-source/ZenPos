"""Tenant-safe product identification and external metadata fallback."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from modules.catalog.models import Product, ProductBarcode
from modules.inventory.models import BranchStock
from modules.inventory.services import available_for_sale, branch_on_hand
from modules.purchasing.models import GoodsReceivedLine, GoodsReceivedNote, PurchaseOrder

from .barcode import barcode_candidates, normalize_format_name
from .models import LookupCacheEntry, ProductIntelligenceSettings, SharedCatalogEntry
from .providers import ProviderUnavailable, default_providers, provider_timeout

logger = logging.getLogger(__name__)

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_METADATA_LIMITS = {
    "name": 255,
    "brand": 120,
    "category": 120,
    "pack_size": 64,
    "image_url": 500,
    "source_url": 500,
    "external_id": 64,
    "provider": 64,
    "attribution": 255,
}


def settings_for(organization) -> ProductIntelligenceSettings:
    settings, _ = ProductIntelligenceSettings.objects.get_or_create(organization=organization)
    return settings


def _clean_text(value, limit: int) -> str:
    return _CONTROL.sub(" ", str(value or "")).strip()[:limit]


def clean_metadata(metadata: dict) -> dict:
    """Allowlist and bound every value persisted or returned to a client."""
    cleaned = {}
    for key, limit in _METADATA_LIMITS.items():
        value = _clean_text(metadata.get(key), limit)
        if value:
            cleaned[key] = value
    for key in ("image_url", "source_url"):
        value = cleaned.get(key, "")
        if value and not value.lower().startswith("https://"):
            cleaned.pop(key, None)
    return cleaned


def local_product_matches(organization, barcode: str, barcode_format: str = ""):
    """Find exact barcode/SKU matches without crossing the tenant boundary."""
    candidates = barcode_candidates(barcode, barcode_format=barcode_format)
    if not candidates:
        return []
    barcode_query = Q()
    for candidate in candidates:
        barcode_query |= Q(barcode__iexact=candidate)
    barcode_rows = (
        ProductBarcode.objects.filter(organization=organization)
        .filter(barcode_query)
        .select_related("product", "product__unit")
    )
    products = {
        row.product_id: row.product
        for row in barcode_rows
        if row.product.organization_id == organization.pk
        and row.product.is_active
        and row.product.deleted_at is None
    }
    # A typed internal SKU is useful on low-powered USB scanners and manual
    # entry, but it is only an exact match, never a fuzzy identity decision.
    raw = str(barcode or "").strip()
    sku_matches = Product.objects.filter(
        organization=organization,
        sku__iexact=raw,
        is_active=True,
        deleted_at__isnull=True,
    ).select_related("unit")
    products.update({product.pk: product for product in sku_matches})
    return sorted(products.values(), key=lambda product: str(product.pk))


def _product_barcodes(product) -> list[str]:
    return list(
        product.barcodes.order_by("-is_primary", "barcode").values_list("barcode", flat=True)
    )


def product_preview(product, *, branch=None, include_cost: bool = False) -> dict:
    """Existing-product preview; this function never writes stock.

    Cost is commercially sensitive and is opt-in for callers that already
    have purchasing/inventory permission.  The default matches the existing
    cashier catalogue lookup, which never exposes it to product viewers.
    """
    on_hand = (
        branch_on_hand(product, branch) if branch is not None else Decimal(product.stock_level)
    )
    available = (
        available_for_sale(product, branch) if branch is not None else Decimal(product.stock_level)
    )
    preview = {
        "id": str(product.pk),
        "name": product.name,
        "sku": product.sku,
        "price": str(product.price),
        "unit": str(product.unit_id) if product.unit_id else None,
        "unit_abbreviation": product.unit.abbreviation if product.unit_id else "",
        "category": str(product.category_id) if product.category_id else None,
        "category_name": product.category.name if product.category_id else "",
        "brand": str(product.brand_id) if product.brand_id else None,
        "brand_name": product.brand.name if product.brand_id else "",
        "barcodes": _product_barcodes(product),
        "track_inventory": product.track_inventory,
        "branch_stock": str(on_hand),
        "available_stock": str(available),
        "stock_level": product.stock_level,
        "low_stock_threshold": product.low_stock_threshold,
    }
    if include_cost:
        preview["cost_price"] = str(product.cost_price)
    return preview


def receiving_context(product, *, organization, branch=None) -> dict:
    """Return PO/receipt context for the existing-product preview.

    Only the caller's tenant is queried. Draft GRNs are pending work, not stock
    movements; their quantities are reported separately from on-hand stock.
    """
    lines = GoodsReceivedLine.objects.filter(
        product=product,
        grn__organization=organization,
        grn__deleted_at__isnull=True,
    ).select_related("grn", "grn__purchase_order", "grn__supplier", "purchase_order_line")
    if branch is not None:
        lines = lines.filter(grn__branch=branch)
    lines = lines.order_by("-grn__created_at")[:20]
    pending = []
    recent = []
    for line in lines:
        grn = line.grn
        row = {
            "grn": str(grn.pk),
            "grn_number": grn.number,
            "grn_status": grn.status,
            "purchase_order": str(grn.purchase_order_id) if grn.purchase_order_id else None,
            "purchase_order_number": grn.purchase_order.number if grn.purchase_order_id else "",
            "supplier": str(grn.supplier_id) if grn.supplier_id else None,
            "supplier_name": grn.supplier.name if grn.supplier_id else "",
            "quantity_received": str(line.quantity_received),
            "quantity_damaged": str(getattr(line, "quantity_damaged", 0)),
            "quantity_rejected": str(getattr(line, "quantity_rejected", 0)),
            "unit_cost": str(line.unit_cost),
        }
        if grn.status == GoodsReceivedNote.Status.DRAFT:
            pending.append(row)
        else:
            recent.append(row)
    open_orders = []
    orders = (
        PurchaseOrder.objects.filter(
            organization=organization,
            lines__product=product,
            status__in=[PurchaseOrder.Status.APPROVED, PurchaseOrder.Status.PARTIALLY_RECEIVED],
            deleted_at__isnull=True,
        )
        .select_related("supplier", "branch")
        .distinct()
    )
    if branch is not None:
        orders = orders.filter(branch=branch)
    for order in orders[:10]:
        po_lines = [line for line in order.lines.all() if line.product_id == product.pk]
        open_orders.append(
            {
                "id": str(order.pk),
                "number": order.number,
                "branch": str(order.branch_id),
                "supplier": str(order.supplier_id),
                "supplier_name": order.supplier.name,
                "outstanding_quantity": str(
                    sum((line.quantity_outstanding for line in po_lines), Decimal("0"))
                ),
            }
        )
    return {
        "pending_receipts": pending,
        "recent_receipts": recent[:5],
        "open_purchase_orders": open_orders,
    }


def _cache_key(organization, provider: str) -> str:
    digest = hashlib.sha256(f"{organization.pk}:{provider}".encode()).hexdigest()[:24]
    return f"product-intel:rate:{digest}:{timezone.now().strftime('%Y%m%d%H%M')}"


def _check_rate_limit(organization, provider: str, limit: int) -> None:
    if limit <= 0:
        return
    key = _cache_key(organization, provider)
    # Django's local-memory cache is sufficient for the standalone/low-powered
    # deployment. No Redis or Celery dependency is introduced. The DB cache or
    # a shared cache can be configured by an installation that needs cross-
    # process limits; provider timeouts still bound every request.
    try:
        if cache.add(key, 1, timeout=60):
            return
        value = cache.incr(key)
    except (ValueError, AttributeError):
        cache.set(key, 1, timeout=60)
        return
    if value > limit:
        raise ProviderUnavailable("The lookup rate limit has been reached; try again shortly.")


def _cache_ttl() -> timedelta:
    import os

    try:
        minutes = int(os.environ.get("PRODUCT_LOOKUP_CACHE_MINUTES", "1440"))
    except ValueError:
        minutes = 1440
    return timedelta(minutes=min(max(minutes, 1), 10080))


def _rate_limit() -> int:
    import os

    try:
        return min(max(int(os.environ.get("PRODUCT_LOOKUP_RATE_LIMIT", "30")), 1), 600)
    except ValueError:
        return 30


def _read_cache(organization, key: str):
    entry = LookupCacheEntry.objects.filter(
        organization=organization, barcode=key, expires_at__gt=timezone.now()
    ).first()
    if entry is None:
        return None
    if entry.status == LookupCacheEntry.Status.NOT_FOUND:
        return {"found": False, "source": "local_cache", "metadata": {}, "warnings": []}
    return {
        "found": True,
        "source": "local_cache",
        "metadata": clean_metadata(entry.payload),
        "provider": entry.provider,
        "attribution": entry.attribution,
        "source_url": entry.source_url,
        "image_url": entry.image_url,
        "cache_id": str(entry.pk),
        "warnings": [],
    }


def _write_cache(
    organization, key: str, fmt: str, result: dict, *, found: bool
) -> LookupCacheEntry:
    metadata = clean_metadata(result.get("metadata") or {})
    ttl = _cache_ttl() if found else timedelta(minutes=15)
    entry, _ = LookupCacheEntry.objects.update_or_create(
        organization=organization,
        barcode=key,
        defaults={
            "barcode_format": fmt,
            "status": LookupCacheEntry.Status.FOUND if found else LookupCacheEntry.Status.NOT_FOUND,
            "payload": metadata,
            "provider": _clean_text(result.get("provider"), 64),
            "attribution": _clean_text(result.get("attribution"), 255),
            "source_url": metadata.get("source_url", ""),
            "image_url": metadata.get("image_url", ""),
            "expires_at": timezone.now() + ttl,
        },
    )
    return entry


def _shared_lookup(organization, candidates) -> dict | None:
    if not settings_for(organization).shared_catalog_opt_in:
        return None
    entry = SharedCatalogEntry.objects.filter(
        status=SharedCatalogEntry.Status.APPROVED, barcode__in=candidates
    ).first()
    if entry is None:
        return None
    metadata = clean_metadata(
        {
            "name": entry.name,
            "brand": entry.brand,
            "category": entry.category,
            "pack_size": entry.pack_size,
            "image_url": entry.image_url,
            "source_url": entry.source_url,
            "provider": "shared_zenpos_catalogue",
            "attribution": entry.attribution,
        }
    )
    return {
        "found": True,
        "source": "shared_catalogue",
        "metadata": metadata,
        "provider": "shared_zenpos_catalogue",
        "attribution": entry.attribution,
        "source_url": entry.source_url,
        "image_url": entry.image_url,
        "warnings": [],
    }


def lookup_metadata(
    organization, barcode: str, *, barcode_format: str = "", providers=None
) -> dict:
    """Resolve metadata after local catalogue misses, with graceful fallback."""
    candidates = barcode_candidates(barcode, barcode_format=barcode_format)
    if not candidates:
        raise ValidationError({"barcode": "A valid barcode is required."})
    key = candidates[0]
    fmt = normalize_format_name(barcode_format)
    cached = _read_cache(organization, key)
    if cached is not None:
        return cached
    shared = _shared_lookup(organization, candidates)
    if shared is not None:
        return shared
    settings = settings_for(organization)
    if not settings.external_lookup_enabled:
        return {
            "found": False,
            "source": "disabled",
            "metadata": {},
            "warnings": [
                "External lookup is disabled for this organization; enter the product manually."
            ],
        }

    warnings = []
    adapters = providers if providers is not None else default_providers(timeout=provider_timeout())
    for adapter in adapters:
        if not getattr(adapter, "enabled", True):
            continue
        try:
            _check_rate_limit(organization, adapter.name, _rate_limit())
            result = adapter.lookup(key)
            if result is None:
                continue
            metadata = clean_metadata(result.metadata())
            if not metadata.get("name"):
                continue
            response = {
                "found": True,
                "source": "external",
                "metadata": metadata,
                "provider": adapter.name,
                "attribution": metadata.get("attribution", adapter.attribution),
                "source_url": metadata.get("source_url", ""),
                "image_url": metadata.get("image_url", ""),
                "warnings": warnings,
            }
            entry = _write_cache(organization, key, fmt, response, found=True)
            response["cache_id"] = str(entry.pk)
            return response
        except ProviderUnavailable as exc:
            warnings.append(f"{adapter.name}: {str(exc)}")
            logger.info("Product lookup provider %s unavailable", adapter.name)
        except Exception:
            # A broken optional provider must never prevent manual registration.
            warnings.append(f"{adapter.name}: lookup failed; enter the product manually.")
            logger.exception("Unexpected product lookup provider failure: %s", adapter.name)
    response = {
        "found": False,
        "source": "external",
        "metadata": {},
        "warnings": warnings or ["No external metadata found; enter the product manually."],
    }
    entry = _write_cache(organization, key, fmt, response, found=False)
    response["cache_id"] = str(entry.pk)
    return response


def branch_stock_row(product, branch):
    return BranchStock.objects.filter(product=product, branch=branch).first()
