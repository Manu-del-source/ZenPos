"""Wire validation for intelligent scan-to-inventory endpoints."""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from .barcode import validate_barcode
from .lookup import clean_metadata


class LookupSerializer(serializers.Serializer):
    barcode = serializers.CharField(max_length=64, trim_whitespace=False)
    barcode_format = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )
    branch = serializers.UUIDField(required=False, allow_null=True)

    def validate_barcode(self, value):
        try:
            cleaned, _, check_ok = validate_barcode(
                value, barcode_format=self.initial_data.get("barcode_format", "")
            )
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        if not check_ok:
            raise serializers.ValidationError("The retail check digit is invalid.")
        return cleaned


class ProductRegistrationSerializer(serializers.Serializer):
    barcode = serializers.CharField(max_length=64, trim_whitespace=False)
    barcode_format = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )
    name = serializers.CharField(max_length=255, trim_whitespace=True)
    sku = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    price = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))
    cost_price = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"))
    category = serializers.UUIDField(required=False, allow_null=True)
    brand = serializers.UUIDField(required=False, allow_null=True)
    unit = serializers.UUIDField(required=False, allow_null=True)
    tax_rate = serializers.UUIDField(required=False, allow_null=True)
    low_stock_threshold = serializers.IntegerField(min_value=0, default=10)
    track_inventory = serializers.BooleanField(default=True)
    is_active = serializers.BooleanField(default=True)
    sale_by_weight = serializers.BooleanField(default=False)
    weighted_barcode_code = serializers.CharField(
        max_length=16, required=False, allow_blank=True, default=""
    )
    opening_quantity = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0"), default=Decimal("0")
    )
    branch = serializers.UUIDField(required=False, allow_null=True)
    supplier = serializers.UUIDField(required=False, allow_null=True)
    supplier_name = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    pack_size = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    client_key = serializers.UUIDField(required=False, allow_null=True)
    source = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default="manual"
    )
    provider = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    attribution = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    metadata = serializers.JSONField(required=False, default=dict)

    def validate_barcode(self, value):
        fmt = self.initial_data.get("barcode_format", "")
        try:
            cleaned, detected, check_ok = validate_barcode(value, barcode_format=fmt)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        if not check_ok:
            raise serializers.ValidationError(
                "The retail check digit is invalid. Verify the barcode or enter an internal code."
            )
        self._barcode_format = detected
        return cleaned

    def validate_name(self, value):
        if not value.strip():
            raise serializers.ValidationError("A product name is required.")
        return value.strip()

    def validate_metadata(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Metadata must be an object.")
        return clean_metadata(value)

    def validate(self, attrs):
        attrs["barcode_format"] = getattr(self, "_barcode_format", attrs.get("barcode_format", ""))
        if attrs.get("opening_quantity", 0) > 0 and not attrs.get("branch"):
            raise serializers.ValidationError({"branch": "Choose a branch for opening stock."})
        if attrs.get("supplier") and attrs.get("supplier_name"):
            raise serializers.ValidationError(
                {"supplier": "Choose an existing supplier or enter a new name, not both."}
            )
        if attrs.get("sale_by_weight") and not attrs.get("weighted_barcode_code"):
            raise serializers.ValidationError(
                {"weighted_barcode_code": "A weighted product code is required."}
            )
        if attrs.get("weighted_barcode_code") and not attrs["weighted_barcode_code"].isdigit():
            raise serializers.ValidationError({"weighted_barcode_code": "Use digits only."})
        # Unit fractional validation is completed in the service after the
        # tenant-scoped UUID has been resolved to a Unit row.
        return attrs


class RegistrationBatchSerializer(serializers.Serializer):
    client_key = serializers.UUIDField()
    branch = serializers.UUIDField(required=False, allow_null=True)
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class RegistrationBatchItemSerializer(serializers.Serializer):
    client_item_id = serializers.UUIDField()
    barcode = serializers.CharField(max_length=64, trim_whitespace=False)
    payload = serializers.JSONField(default=dict)

    def validate_barcode(self, value):
        try:
            cleaned, _, check_ok = validate_barcode(
                value, barcode_format=self.initial_data.get("payload", {}).get("barcode_format", "")
            )
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        if not check_ok:
            raise serializers.ValidationError("The retail check digit is invalid.")
        return cleaned

    def validate_payload(self, value):
        if not isinstance(value, dict) or len(value) > 60:
            raise serializers.ValidationError("Payload must be a small JSON object.")
        return value


class ProductIntelligenceSettingsSerializer(serializers.Serializer):
    external_lookup_enabled = serializers.BooleanField(required=False)
    shared_catalog_opt_in = serializers.BooleanField(required=False)
    ai_recognition_enabled = serializers.BooleanField(required=False)


class SharedCatalogSubmissionSerializer(serializers.Serializer):
    barcode = serializers.CharField(max_length=64, trim_whitespace=False)
    barcode_format = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )
    name = serializers.CharField(max_length=255, trim_whitespace=True)
    brand = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    category = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    pack_size = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    image_url = serializers.URLField(max_length=500, required=False, allow_blank=True, default="")
    source_url = serializers.URLField(max_length=500, required=False, allow_blank=True, default="")
    attribution = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )

    def validate_barcode(self, value):
        try:
            cleaned, _, check_ok = validate_barcode(
                value, barcode_format=self.initial_data.get("barcode_format", "")
            )
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        if not check_ok:
            raise serializers.ValidationError("The retail check digit is invalid.")
        return cleaned

    def validate(self, attrs):
        attrs["metadata"] = clean_metadata(attrs)
        return attrs


class SharedCatalogModerationSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=("APPROVED", "REJECTED"))


class ReceivingScanSerializer(serializers.Serializer):
    branch = serializers.UUIDField()
    barcode = serializers.CharField(max_length=64, trim_whitespace=False)
    barcode_format = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )
    purchase_order = serializers.UUIDField(required=False, allow_null=True)
    supplier = serializers.UUIDField(required=False, allow_null=True)
    grn = serializers.UUIDField(required=False, allow_null=True)
    pack_type = serializers.ChoiceField(choices=("UNIT", "PACK", "CARTON"), default="UNIT")
    scanned_quantity = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001")
    )
    units_per_pack = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001"), required=False, allow_null=True
    )
    quantity_damaged = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0"), default=Decimal("0")
    )
    quantity_rejected = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0"), default=Decimal("0")
    )
    unit_cost = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False, allow_null=True
    )
    invoice_reference = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    delivery_note = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    batch_number = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    expiry_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    client_key = serializers.UUIDField()

    def validate_barcode(self, value):
        try:
            cleaned, detected, check_ok = validate_barcode(
                value, barcode_format=self.initial_data.get("barcode_format", "")
            )
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        if not check_ok:
            raise serializers.ValidationError("The retail check digit is invalid.")
        self._barcode_format = detected
        return cleaned

    def validate(self, attrs):
        attrs["barcode_format"] = getattr(self, "_barcode_format", attrs.get("barcode_format", ""))
        pack_type = attrs.get("pack_type", "UNIT")
        units = attrs.get("units_per_pack")
        if pack_type != "UNIT" and units is None:
            raise serializers.ValidationError(
                {"units_per_pack": "Enter the supplier-confirmed units per pack/carton."}
            )
        attrs["units_per_pack"] = units if units is not None else Decimal("1")
        total = attrs["scanned_quantity"] * attrs["units_per_pack"]
        # Discrepancies are recorded in base units, just like accepted stock.
        if attrs.get("quantity_damaged", 0) + attrs.get("quantity_rejected", 0) > total:
            raise serializers.ValidationError(
                "Damaged and rejected quantities cannot exceed the scanned quantity."
            )
        attrs["quantity_received"] = (
            total - attrs.get("quantity_damaged", 0) - attrs.get("quantity_rejected", 0)
        )
        if attrs["quantity_received"] <= 0:
            raise serializers.ValidationError("At least one accepted unit is required.")
        if attrs.get("purchase_order") and attrs.get("supplier"):
            raise serializers.ValidationError(
                {"supplier": "The supplier is derived from the purchase order."}
            )
        if not attrs.get("purchase_order") and not attrs.get("supplier") and not attrs.get("grn"):
            # PO receipts derive supplier from the order; non-PO receipts need
            # an explicit supplier. Existing GRN scans may omit both.
            raise serializers.ValidationError(
                {"supplier": "Choose a supplier for non-PO receiving."}
            )
        return attrs


class ReceivingConfirmSerializer(serializers.Serializer):
    grn = serializers.UUIDField()
    client_key = serializers.UUIDField(required=False, allow_null=True)
