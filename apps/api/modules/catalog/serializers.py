from django.db import transaction
from rest_framework import serializers

from modules.branches.models import Branch
from modules.core.serializers import OrganizationScopedSerializerMixin
from modules.inventory.models import InventoryMovement
from modules.inventory.services import (
    OPENING_STOCK_REFERENCE_TYPE,
    initialize_opening_stock,
)
from modules.organizations.models import Organization
from modules.product_intel.models import ProductSkuRegistry
from modules.product_intel.sku import allocate_sku, register_product_sku, sku_exists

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

    # Opening stock is not a catalogue column: it is a branch stock movement.
    # These fields accept it together with the product so registration and the
    # first balance commit as one transaction. Stock cannot be set on an
    # existing product this way — that is a Goods Receiving receipt or an
    # authorised adjustment.
    opening_stock = serializers.DecimalField(
        max_digits=12, decimal_places=3, required=False, write_only=True
    )
    opening_stock_branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(), required=False, allow_null=True, write_only=True
    )
    opening_stock_reason = serializers.CharField(
        required=False, allow_blank=True, max_length=255, write_only=True
    )
    opening_stock_reference = serializers.CharField(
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
            "product_type",
            "specifications",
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
            "opening_stock",
            "opening_stock_branch",
            "opening_stock_reason",
            "opening_stock_reference",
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
        attrs = self._validate_opening_stock(attrs)
        replay = self._opening_stock_replay(
            reference=attrs.get("opening_stock_reference", ""),
            organization_id=getattr(self.request_user, "organization_id", None),
        )
        if replay is not None:
            self._assert_opening_replay_matches(attrs, replay)
        return attrs

    def _opening_stock_replay(self, *, reference, organization_id):
        """Return the opening movement identified by a registration retry."""
        reference = str(reference or "").strip()[:64]
        if not reference or organization_id is None:
            return None
        return (
            InventoryMovement.objects.filter(
                organization_id=organization_id,
                reference_type=OPENING_STOCK_REFERENCE_TYPE,
                reference_id=reference,
            )
            .select_related("product", "branch")
            .first()
        )

    def _assert_opening_replay_matches(self, attrs, replay):
        """A reference may replay only the registration that created it."""
        product = replay.product
        matches = True
        for field in (
            "name",
            "sku",
            "product_type",
            "specifications",
            "category",
            "brand",
            "unit",
            "tax_rate",
            "price",
            "cost_price",
            "low_stock_threshold",
            "track_inventory",
            "sale_by_weight",
            "weighted_barcode_code",
            "is_active",
        ):
            if field not in attrs:
                continue
            value = attrs[field]
            # Blank SKU means the server chooses the code, including on retries.
            if field == "sku" and not value:
                continue
            current = getattr(product, field)
            if hasattr(value, "pk") or hasattr(current, "pk"):
                matches = getattr(value, "pk", value) == getattr(current, "pk", current)
            else:
                matches = value == current
            if not matches:
                break

        if matches and "barcode" in attrs:
            primary = product.barcodes.filter(is_primary=True).first()
            matches = (attrs["barcode"] or "") == (primary.barcode if primary else "")
        if matches:
            branch = attrs.get("opening_stock_branch")
            matches = (
                attrs.get("opening_stock") == replay.quantity
                and getattr(branch, "pk", None) == replay.branch_id
                and ((attrs.get("opening_stock_reason") or "").strip() or "Opening stock")
                == replay.notes
            )
        if not matches:
            raise serializers.ValidationError(
                {
                    "opening_stock_reference": (
                        "This reference was already used for a different registration. "
                        "Start a new registration with a new reference."
                    )
                }
            )

    def _validate_opening_stock(self, attrs):
        """Opening stock is a create-time, branch-scoped event.

        The branch is required rather than defaulted: an opening balance that
        lands at the wrong shop is a stock discrepancy before anyone notices.
        The client is expected to preselect the only branch an employee can
        work in, but the server still insists on being told which one.
        """
        quantity = attrs.get("opening_stock")
        branch = attrs.get("opening_stock_branch")
        reference = (attrs.get("opening_stock_reference") or "").strip()

        if quantity is None and branch is None and not reference:
            return attrs

        if self.instance is not None:
            raise serializers.ValidationError(
                {
                    "opening_stock": (
                        "Opening stock is recorded only when a product is registered. "
                        "Add stock with Goods Receiving or an authorised stock adjustment."
                    )
                }
            )
        if quantity is None:
            raise serializers.ValidationError(
                {"opening_stock": "Enter the quantity of opening stock, or leave it blank."}
            )
        if quantity == 0:
            # Nothing to open: register the product alone rather than send the
            # client chasing a "must be greater than zero" error for a blank
            # opening quantity.
            attrs["opening_stock"] = None
            attrs["opening_stock_branch"] = None
            return attrs
        if quantity < 0:
            raise serializers.ValidationError(
                {"opening_stock": "Opening stock cannot be negative."}
            )
        if branch is None:
            raise serializers.ValidationError(
                {
                    "opening_stock_branch": (
                        "Choose the branch that receives this opening stock. If you "
                        "are assigned to one branch it is selected for you."
                    )
                }
            )
        if not attrs.get("track_inventory", getattr(self.instance, "track_inventory", True)):
            raise serializers.ValidationError(
                {
                    "opening_stock": (
                        "Turn on stock tracking to record opening stock for this product."
                    )
                }
            )
        organization_id = getattr(self.request_user, "organization_id", None)
        if organization_id is not None and branch.organization_id != organization_id:
            raise serializers.ValidationError(
                {"opening_stock_branch": "That branch belongs to a different organization."}
            )
        attrs["opening_stock_reference"] = reference
        return attrs

    def validate_specifications(self, value):
        if not isinstance(value, dict) or len(value) > 20:
            raise serializers.ValidationError("Enter at most 20 named specifications.")
        clean = {}
        seen = set()
        for key, item in value.items():
            if not isinstance(key, str) or not isinstance(item, str):
                raise serializers.ValidationError("Specification names and values must be text.")
            key, item = key.strip(), item.strip()
            if not key or not item or len(key) > 60 or len(item) > 200:
                raise serializers.ValidationError(
                    "Use non-empty names up to 60 and values up to 200 characters."
                )
            if key.casefold() in seen:
                raise serializers.ValidationError("Specification names must be unique.")
            if key.casefold() == "pages" and (
                not item.isascii() or not item.isdecimal() or not 1 <= int(item) <= 100000
            ):
                raise serializers.ValidationError(
                    "Pages must be a whole number from 1 to 100000."
                )
            seen.add(key.casefold())
            clean[key] = item
        return clean

    def validate_sku(self, value):
        """Preserve supplied codes and reject case-insensitive duplicates."""
        value = (value or "").strip()
        organization = getattr(self.request_user, "organization", None)
        if value and organization is not None:
            replay = self._opening_stock_replay(
                reference=self.initial_data.get("opening_stock_reference"),
                organization_id=organization.pk,
            )
            exclude_id = self.instance.pk if self.instance is not None else None
            if replay is not None:
                exclude_id = replay.product_id
            if sku_exists(organization, value, exclude_product_id=exclude_id):
                raise serializers.ValidationError("This SKU is already used in this organization.")
        return value

    @staticmethod
    def _allocate_catalogue_sku(organization, attrs, *, instance=None):
        """Use the scan workspace's sequence, preserving explicitly supplied SKUs."""
        requested = (attrs.get("sku") or "").strip()
        if not requested and instance is not None:
            requested = instance.sku
        if requested:
            if sku_exists(
                organization, requested, exclude_product_id=instance.pk if instance else None
            ):
                raise serializers.ValidationError({"sku": "This SKU is already used."})
            return requested
        specs = attrs.get("specifications", getattr(instance, "specifications", {}))
        specs = {key.casefold(): value for key, value in specs.items()}
        pack = specs.get("pack size") or (
            f"{specs['pages']}P" if specs.get("pages") else specs.get("size", "")
        )
        return allocate_sku(
            organization=organization,
            name=attrs.get("name", getattr(instance, "name", "")),
            pack_size=pack,
        )

    def validate_barcode(self, value):
        organization_id = getattr(self.request_user, "organization_id", None)
        matches = ProductBarcode.objects.filter(organization_id=organization_id, barcode=value)
        if self.instance:
            matches = matches.exclude(product=self.instance)
        replay = self._opening_stock_replay(
            reference=self.initial_data.get("opening_stock_reference"),
            organization_id=organization_id,
        )
        if replay is not None:
            matches = matches.exclude(product_id=replay.product_id)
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
        """Register the product and its opening stock as one unit of work.

        A retried registration that carries the same ``opening_stock_reference``
        returns the product the first attempt created: the opening balance is
        already in the ledger, and creating a second product for it would leave
        two rows describing one delivery.
        """
        opening_reference = (validated_data.get("opening_stock_reference", "") or "").strip()[:64]
        organization = validated_data.get("organization")
        # Share the tenant lock with scan registration and bulk import so manual
        # and generated codes cannot race each other.
        Organization.objects.select_for_update().get(pk=organization.pk)
        if opening_reference:
            replay = self._opening_stock_replay(
                reference=opening_reference, organization_id=organization.pk
            )
            if replay is not None:
                self._assert_opening_replay_matches(validated_data, replay)
                return replay.product

        barcode = validated_data.pop("barcode", None)
        opening_stock = validated_data.pop("opening_stock", None)
        opening_branch = validated_data.pop("opening_stock_branch", None)
        opening_reason = validated_data.pop("opening_stock_reason", "") or ""
        validated_data.pop("opening_stock_reference", None)

        validated_data["sku"] = self._allocate_catalogue_sku(organization, validated_data)
        product = super().create(validated_data)
        register_product_sku(product=product, sku=product.sku)
        self._save_barcode(product, barcode)

        if opening_stock is not None and opening_branch is not None:
            request = self.context.get("request")
            user = getattr(request, "user", None)
            initialize_opening_stock(
                product=product,
                branch=opening_branch,
                quantity=opening_stock,
                actor=user if getattr(user, "is_authenticated", False) else None,
                reason=opening_reason or "Opening stock",
                reference_id=opening_reference,
                request=request,
            )
        return product

    @transaction.atomic
    def get_organization(self, obj):
        return str(obj.organization_id)

    @transaction.atomic
    def update(self, instance, validated_data):
        """Apply the update and, if the selling price moved, record why."""
        barcode = validated_data.pop("barcode", None)
        old_price = instance.price
        sync_sku = "sku" in validated_data
        if sync_sku:
            Organization.objects.select_for_update().get(pk=instance.organization_id)
            validated_data["sku"] = self._allocate_catalogue_sku(
                instance.organization, validated_data, instance=instance
            )
        product = super().update(instance, validated_data)
        if sync_sku:
            ProductSkuRegistry.objects.update_or_create(
                product=product, defaults={"organization": product.organization, "sku": product.sku}
            )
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
