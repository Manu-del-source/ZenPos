from django.db import transaction
from rest_framework import serializers

from modules.core.serializers import OrganizationScopedSerializerMixin

from .models import (
    Brand,
    Category,
    PriceHistory,
    Product,
    ProductBarcode,
    TaxRate,
    Unit,
    WeightedBarcodeFormat,
)


class CategorySerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    # A parent category from another organization would cross the tenant
    # boundary while looking like an ordinary hierarchy.
    organization_bound_fields = ("parent",)

    class Meta:
        model = Category
        fields = ("id", "organization", "parent", "name", "is_active")
        read_only_fields = ("id", "organization")


class BrandSerializer(serializers.ModelSerializer):
    class Meta:
        model = Brand
        fields = ("id", "organization", "name")
        read_only_fields = ("id", "organization")


class UnitSerializer(serializers.ModelSerializer):
    class Meta:
        model = Unit
        fields = ("id", "organization", "name", "abbreviation", "allows_fraction")
        read_only_fields = ("id", "organization")


class TaxRateSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaxRate
        fields = ("id", "organization", "name", "rate", "is_inclusive")
        read_only_fields = ("id", "organization")


class ProductBarcodeSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    organization_bound_fields = ("product",)

    class Meta:
        model = ProductBarcode
        fields = ("id", "organization", "product", "barcode", "is_primary", "created_at")
        read_only_fields = ("id", "organization", "created_at")


class PriceHistorySerializer(serializers.ModelSerializer):
    changed_by_name = serializers.ReadOnlyField(source="changed_by.username")

    class Meta:
        model = PriceHistory
        fields = (
            "id",
            "product",
            "old_price",
            "new_price",
            "changed_by",
            "changed_by_name",
            "reason",
            "created_at",
        )
        read_only_fields = fields


class ProductSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    organization = serializers.SerializerMethodField()
    organization_bound_fields = ("category", "brand", "unit", "tax_rate")

    barcode = serializers.CharField(
        required=False, allow_blank=True, max_length=64, write_only=True
    )
    barcodes = ProductBarcodeSerializer(many=True, read_only=True)
    category_name = serializers.ReadOnlyField(source="category.name")
    brand_name = serializers.ReadOnlyField(source="brand.name")
    unit_abbreviation = serializers.ReadOnlyField(source="unit.abbreviation")
    unit_allows_fraction = serializers.BooleanField(source="unit.allows_fraction", read_only=True)
    tax_rate_name = serializers.ReadOnlyField(source="tax_rate.name")
    tax_rate_rate = serializers.SerializerMethodField()
    tax_rate_is_inclusive = serializers.SerializerMethodField()

    def get_tax_rate_rate(self, obj):
        return str(obj.tax_rate.rate) if obj.tax_rate_id else None

    def get_tax_rate_is_inclusive(self, obj):
        return obj.tax_rate.is_inclusive if obj.tax_rate_id else None

    class Meta:
        model = Product
        fields = (
            "id",
            "organization",
            "name",
            "sku",
            "category",
            "category_name",
            "brand",
            "brand_name",
            "unit",
            "unit_abbreviation",
            "unit_allows_fraction",
            "tax_rate",
            "tax_rate_name",
            "tax_rate_rate",
            "tax_rate_is_inclusive",
            "price",
            "cost_price",
            "low_stock_threshold",
            "track_inventory",
            "sale_by_weight",
            "weighted_barcode_code",
            "is_active",
            "stock_level",
            "barcodes",
            "barcode",
            "created_at",
            "updated_at",
        )
        # Stock is read-only here on purpose: it may only move through a recorded
        # adjustment or a sale, never by patching the product.
        read_only_fields = (
            "id",
            "organization",
            "stock_level",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        unit = attrs.get("unit", getattr(self.instance, "unit", None))
        sale_by_weight = attrs.get(
            "sale_by_weight", getattr(self.instance, "sale_by_weight", False)
        )
        code = attrs.get(
            "weighted_barcode_code", getattr(self.instance, "weighted_barcode_code", "")
        )
        if sale_by_weight and (unit is None or not unit.allows_fraction):
            raise serializers.ValidationError(
                {"unit": "Weighted products require a unit that allows fractional quantities."}
            )
        if sale_by_weight and not code:
            raise serializers.ValidationError(
                {"weighted_barcode_code": "A weighted barcode product code is required."}
            )
        if code and not code.isdigit():
            raise serializers.ValidationError(
                {"weighted_barcode_code": "Use digits only for the scale product code."}
            )
        return attrs

    def validate_sku(self, value):
        """Reject case-insensitive duplicates without rewriting legacy SKUs."""
        value = (value or "").strip()
        organization_id = getattr(self.request_user, "organization_id", None)
        if value and organization_id is not None:
            matches = Product.all_objects.filter(
                organization_id=organization_id, sku__iexact=value
            )
            if self.instance is not None:
                matches = matches.exclude(pk=self.instance.pk)
            if matches.exists():
                raise serializers.ValidationError(
                    "This SKU is already used in this organization."
                )
        return value

    def validate_barcode(self, value):
        organization_id = getattr(self.request_user, "organization_id", None)
        matches = ProductBarcode.objects.filter(organization_id=organization_id, barcode=value)
        if self.instance:
            matches = matches.exclude(product=self.instance)
        if value and matches.exists():
            raise serializers.ValidationError(
                "This barcode is already assigned to another product."
            )
        return value

    def _save_barcode(self, product, barcode):
        if barcode is None:
            return
        primary = product.barcodes.filter(is_primary=True)
        if not barcode:
            primary.delete()
            return
        primary.update(is_primary=False)
        match, _ = ProductBarcode.objects.get_or_create(
            organization=product.organization,
            barcode=barcode,
            defaults={"product": product, "is_primary": True},
        )
        if match.product_id != product.pk:
            raise serializers.ValidationError({"barcode": "Barcode is already assigned."})
        if not match.is_primary:
            match.is_primary = True
            match.save(update_fields=["is_primary", "updated_at"])

    @transaction.atomic
    def create(self, validated_data):
        barcode = validated_data.pop("barcode", None)
        product = super().create(validated_data)
        self._save_barcode(product, barcode)
        return product

    @transaction.atomic
    def get_organization(self, obj):
        return str(obj.organization_id)

    @transaction.atomic
    def update(self, instance, validated_data):
        """Apply the update and, if the selling price moved, record why."""
        barcode = validated_data.pop("barcode", None)
        old_price = instance.price
        product = super().update(instance, validated_data)
        self._save_barcode(product, barcode)

        if old_price != product.price:
            user = getattr(self.context.get("request"), "user", None)
            PriceHistory.objects.create(
                product=product,
                old_price=old_price,
                new_price=product.price,
                changed_by=user if getattr(user, "is_authenticated", False) else None,
            )

        return product


class WeightedBarcodeFormatSerializer(serializers.ModelSerializer):
    class Meta:
        model = WeightedBarcodeFormat
        fields = (
            "id",
            "name",
            "barcode_length",
            "prefix",
            "product_code_start",
            "product_code_length",
            "quantity_start",
            "quantity_length",
            "quantity_decimal_places",
            "verify_ean13_check_digit",
            "is_active",
        )
        read_only_fields = ("id",)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        defaults = {
            "barcode_length": 13,
            "prefix": "",
            "product_code_start": 2,
            "product_code_length": 5,
            "quantity_start": 7,
            "quantity_length": 5,
            "quantity_decimal_places": 3,
            "verify_ean13_check_digit": False,
        }
        values = {
            key: attrs.get(key, getattr(self.instance, key, default))
            for key, default in defaults.items()
        }
        code_end = values["product_code_start"] + values["product_code_length"]
        quantity_end = values["quantity_start"] + values["quantity_length"]
        if values["prefix"] and not values["prefix"].isdigit():
            raise serializers.ValidationError(
                {"prefix": "Scale barcode prefixes must contain digits only."}
            )
        if code_end > values["barcode_length"] or quantity_end > values["barcode_length"]:
            raise serializers.ValidationError(
                "Barcode fields must fit within the configured barcode length."
            )
        if set(range(values["product_code_start"], code_end)) & set(
            range(values["quantity_start"], quantity_end)
        ):
            raise serializers.ValidationError("Product code and quantity positions cannot overlap.")
        if values["product_code_start"] < len(values["prefix"]) or values["quantity_start"] < len(
            values["prefix"]
        ):
            raise serializers.ValidationError(
                "Product and quantity fields cannot overlap the barcode prefix."
            )
        if values["quantity_decimal_places"] > values["quantity_length"]:
            raise serializers.ValidationError(
                {"quantity_decimal_places": "Precision cannot exceed the quantity digits."}
            )
        return attrs
