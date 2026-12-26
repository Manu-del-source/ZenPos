"""Persistence for product intelligence and scan registration workflows.

Only non-sensitive catalogue metadata is cached here. In particular, lookup
providers never get a tenant's prices, stock, suppliers, customers or sales.
Stock itself remains in ``inventory`` and receipts remain in ``purchasing``.
"""

from django.conf import settings
from django.db import models

from modules.core.models import BaseModel


class ProductIntelligenceSettings(BaseModel):
    """Per-tenant opt-ins; external lookup is free and on by default.

    Shared catalogue submission and AI recognition are explicitly opt-in. API
    keys are intentionally absent: provider credentials are read from the
    server environment by the provider adapters, never serialized to React.
    """

    organization = models.OneToOneField(
        "organizations.Organization",
        related_name="product_intelligence_settings",
        on_delete=models.CASCADE,
    )
    external_lookup_enabled = models.BooleanField(default=True)
    shared_catalog_opt_in = models.BooleanField(default=False)
    ai_recognition_enabled = models.BooleanField(default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="product_intelligence_settings_updated",
        on_delete=models.SET_NULL,
    )

    def __str__(self):
        return f"Product intelligence settings for {self.organization_id}"


class LookupCacheEntry(BaseModel):
    """A short-lived, organization-local external lookup result."""

    class Status(models.TextChoices):
        FOUND = "FOUND", "Found"
        NOT_FOUND = "NOT_FOUND", "Not found"

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="product_lookup_cache",
        on_delete=models.CASCADE,
    )
    barcode = models.CharField(max_length=64, db_index=True)
    barcode_format = models.CharField(max_length=32, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.FOUND)
    payload = models.JSONField(default=dict, blank=True)
    provider = models.CharField(max_length=64, blank=True, default="")
    attribution = models.CharField(max_length=255, blank=True, default="")
    source_url = models.URLField(max_length=500, blank=True, default="")
    image_url = models.URLField(max_length=500, blank=True, default="")
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "barcode"], name="uniq_lookup_cache_org_barcode"
            )
        ]
        indexes = [
            models.Index(fields=["organization", "expires_at"], name="idx_lookup_cache_expiry")
        ]


class SharedCatalogEntry(BaseModel):
    """Opt-in, moderated, non-sensitive metadata shared by ZenPOS installs.

    There is no required central cloud service. An installation can keep this
    table local, or replicate approved rows through its own controlled sync.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    barcode = models.CharField(max_length=64, unique=True, db_index=True)
    name = models.CharField(max_length=255)
    brand = models.CharField(max_length=120, blank=True, default="")
    category = models.CharField(max_length=120, blank=True, default="")
    pack_size = models.CharField(max_length=64, blank=True, default="")
    image_url = models.URLField(max_length=500, blank=True, default="")
    source = models.CharField(max_length=64, blank=True, default="ZENPOS")
    attribution = models.CharField(max_length=255, blank=True, default="ZenPOS contributors")
    source_url = models.URLField(max_length=500, blank=True, default="")
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="shared_catalog_submissions",
        on_delete=models.SET_NULL,
    )
    submitted_organization = models.ForeignKey(
        "organizations.Organization",
        null=True,
        blank=True,
        related_name="shared_catalog_submissions",
        on_delete=models.SET_NULL,
    )
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="shared_catalog_moderations",
        on_delete=models.SET_NULL,
    )
    moderated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "barcode"], name="idx_shared_catalog_status_code")
        ]


class ProductSkuSequence(BaseModel):
    """A locked per-tenant/per-prefix sequence for automatic SKUs."""

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="product_sku_sequences",
        on_delete=models.CASCADE,
    )
    prefix = models.CharField(max_length=32)
    next_number = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "prefix"], name="uniq_sku_sequence_org_prefix"
            )
        ]


class ProductSkuRegistry(BaseModel):
    """DB-backed uniqueness for SKUs issued by the intelligent workflow.

    Legacy catalogue rows are backfilled only when their SKU is unambiguous;
    legacy duplicates are left untouched and remain visible to the operator.
    New registrations always write this registry in the same transaction as
    the product, so a retry or race cannot issue the same SKU twice.
    """

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="product_sku_registry",
        on_delete=models.CASCADE,
    )
    product = models.OneToOneField(
        "catalog.Product",
        related_name="sku_registry_entry",
        on_delete=models.CASCADE,
    )
    sku = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "sku"], name="uniq_sku_registry_org_sku"
            )
        ]
        indexes = [models.Index(fields=["organization", "sku"], name="idx_sku_registry_lookup")]


class ProductRegistrationRecord(BaseModel):
    """Idempotency and provenance for one confirmed product registration."""

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="product_registration_records",
        on_delete=models.CASCADE,
    )
    product = models.OneToOneField(
        "catalog.Product",
        related_name="registration_record",
        on_delete=models.CASCADE,
    )
    barcode = models.CharField(max_length=64)
    client_key = models.UUIDField(null=True, blank=True)
    source = models.CharField(max_length=32, blank=True, default="manual")
    provider = models.CharField(max_length=64, blank=True, default="")
    attribution = models.CharField(max_length=255, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    payload_hash = models.CharField(max_length=64, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="product_registration_records",
        on_delete=models.SET_NULL,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_key"],
                condition=models.Q(client_key__isnull=False),
                name="uniq_product_registration_client_key",
            )
        ]


class ProductSupplierPreference(BaseModel):
    """Operator-selected supplier metadata, not a stock or purchasing ledger."""

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="product_supplier_preferences",
        on_delete=models.CASCADE,
    )
    product = models.ForeignKey(
        "catalog.Product",
        related_name="supplier_preferences",
        on_delete=models.CASCADE,
    )
    supplier = models.ForeignKey(
        "purchasing.Supplier",
        related_name="product_preferences",
        on_delete=models.PROTECT,
    )
    is_preferred = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product", "supplier"], name="uniq_product_supplier_preference"
            )
        ]


class ReceiptScanRecord(BaseModel):
    """Idempotency record for every scan added to a goods-receipt draft."""

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="receipt_scan_records",
        on_delete=models.CASCADE,
    )
    grn = models.ForeignKey(
        "purchasing.GoodsReceivedNote",
        related_name="scan_records",
        on_delete=models.CASCADE,
    )
    line = models.ForeignKey(
        "purchasing.GoodsReceivedLine",
        null=True,
        blank=True,
        related_name="scan_records",
        on_delete=models.SET_NULL,
    )
    client_key = models.UUIDField()
    payload_hash = models.CharField(max_length=64)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="receipt_scan_records",
        on_delete=models.SET_NULL,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_key"], name="uniq_receipt_scan_client_key"
            )
        ]


class RegistrationBatch(BaseModel):
    """A recoverable bulk product-registration workspace."""

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CANCELLED = "CANCELLED", "Cancelled"

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="product_registration_batches",
        on_delete=models.CASCADE,
    )
    branch = models.ForeignKey(
        "branches.Branch",
        null=True,
        blank=True,
        related_name="product_registration_batches",
        on_delete=models.PROTECT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="product_registration_batches",
        on_delete=models.SET_NULL,
    )
    client_key = models.UUIDField()
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.DRAFT, db_index=True
    )
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "client_key"], name="uniq_registration_batch_client_key"
            )
        ]


class RegistrationBatchItem(BaseModel):
    """One scanned row in a bulk draft; client IDs make retries idempotent."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        REGISTERED = "REGISTERED", "Registered"
        FAILED = "FAILED", "Failed"

    batch = models.ForeignKey(RegistrationBatch, related_name="items", on_delete=models.CASCADE)
    client_item_id = models.UUIDField()
    barcode = models.CharField(max_length=64)
    payload = models.JSONField(default=dict, blank=True)
    product = models.ForeignKey(
        "catalog.Product",
        null=True,
        blank=True,
        related_name="registration_batch_items",
        on_delete=models.SET_NULL,
    )
    sku = models.CharField(max_length=64, blank=True, default="")
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    error = models.TextField(blank=True, default="")
    warnings = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "client_item_id"], name="uniq_registration_item_client_id"
            )
        ]
        indexes = [models.Index(fields=["batch", "status"], name="idx_registration_item_status")]
