"""Department-scoped table and menu management."""

import uuid
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from modules.accounts.permissions import user_has_permission_at_branch
from modules.catalog.models import Product, Unit
from modules.core.audit import record_audit
from modules.core.mixins import BranchScopedMixin
from modules.inventory.models import BranchStock, InventoryMovement, KitchenStock
from modules.inventory.services import apply_stock_movement
from modules.organizations.models import BusinessUnit

from .models import (
    RestaurantMenuEntry,
    RestaurantOrder,
    RestaurantRecipeIngredient,
    RestaurantTable,
)
from .recipes import replace_recipe, validate_ingredient
from .restaurant import occupied_orders, restaurant_departments


class DepartmentSerializer(serializers.ModelSerializer):
    business_unit = serializers.PrimaryKeyRelatedField(queryset=BusinessUnit.objects.all())

    def validate(self, attrs):
        unit = attrs.get("business_unit") or getattr(self.instance, "business_unit", None)
        user = self.context["request"].user
        if (
            unit is None
            or unit.organization_id != user.organization_id
            or not restaurant_departments(BusinessUnit.objects.filter(pk=unit.pk)).exists()
        ):
            raise serializers.ValidationError(
                {"business_unit": "Choose your active restaurant department."}
            )
        if self.instance and unit.pk != self.instance.business_unit_id:
            raise serializers.ValidationError(
                {"business_unit": "A record cannot change department."}
            )
        return attrs


class RestaurantTableSerializer(DepartmentSerializer):
    capacity = serializers.IntegerField(min_value=1, max_value=200)
    occupied = serializers.SerializerMethodField()

    class Meta:
        model = RestaurantTable
        fields = ("id", "business_unit", "name", "capacity", "is_active", "occupied")
        validators = []  # The DB and locked write path enforce case-insensitive uniqueness.

    def get_occupied(self, table):
        if hasattr(table, "occupied"):
            return table.occupied
        return occupied_orders(table.orders.all()).exists()


class RecipeIngredientSerializer(serializers.ModelSerializer):
    ingredient = serializers.PrimaryKeyRelatedField(queryset=Product.objects.all())
    ingredient_name = serializers.CharField(source="ingredient.name", read_only=True)
    unit_abbreviation = serializers.CharField(source="unit.abbreviation", read_only=True)
    quantity = serializers.DecimalField(max_digits=12, decimal_places=3, min_value=Decimal("0.001"))

    class Meta:
        model = RestaurantRecipeIngredient
        fields = ("ingredient", "ingredient_name", "unit_abbreviation", "quantity")
        validators = []


class RestaurantMenuEntrySerializer(DepartmentSerializer):
    product = serializers.PrimaryKeyRelatedField(queryset=Product.all_objects.all())
    product_name = serializers.CharField(source="product.name", read_only=True)
    sku = serializers.CharField(source="product.sku", read_only=True)
    price = serializers.DecimalField(
        source="product.price", max_digits=14, decimal_places=2, read_only=True
    )
    product_available = serializers.SerializerMethodField()
    product_tracks_stock = serializers.BooleanField(
        source="product.track_inventory", read_only=True
    )
    ingredients = RecipeIngredientSerializer(many=True, required=False, max_length=50)

    class Meta:
        model = RestaurantMenuEntry
        fields = (
            "id",
            "business_unit",
            "product",
            "product_name",
            "sku",
            "price",
            "section",
            "is_active",
            "product_available",
            "product_tracks_stock",
            "ingredients",
        )
        validators = []

    def get_product_available(self, entry):
        return entry.product.is_active and entry.product.deleted_at is None

    def validate(self, attrs):
        attrs = super().validate(attrs)
        unit = attrs.get("business_unit") or self.instance.business_unit
        product = attrs.get("product") or self.instance.product
        if product.organization_id != unit.organization_id:
            raise serializers.ValidationError({"product": "Choose a product in this organization."})
        if self.instance and product.pk != self.instance.product_id:
            raise serializers.ValidationError({"product": "A menu entry cannot change product."})
        active = attrs.get("is_active", self.instance.is_active if self.instance else True)
        if active and (not product.is_active or product.deleted_at is not None):
            raise serializers.ValidationError({"product": "Choose an active, unarchived product."})
        return attrs

    def create(self, validated_data):
        ingredients = validated_data.pop("ingredients", None)
        entry = super().create(validated_data)
        if ingredients is not None:
            replace_recipe(entry, ingredients, request=self.context["request"])
        return entry

    def update(self, instance, validated_data):
        ingredients = validated_data.pop("ingredients", None)
        entry = super().update(instance, validated_data)
        if ingredients is not None:
            replace_recipe(entry, ingredients, request=self.context["request"])
        return entry


class DepartmentSetupViewSet(
    BranchScopedMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    organization_field = "business_unit__organization"
    branch_field = "business_unit__branch"
    required_permissions = ("restaurant.setup.manage",)
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .filter(
                business_unit__in=restaurant_departments(BusinessUnit.objects.all()),
            )
        )
        unit_id = self.request.query_params.get("business_unit")
        if unit_id:
            try:
                unit_id = uuid.UUID(unit_id)
            except ValueError as exc:
                raise ValidationError({"business_unit": "Invalid department."}) from exc
            queryset = queryset.filter(business_unit_id=unit_id)
        return queryset

    def _save(self, serializer, *, creating):
        unit = serializer.validated_data.get("business_unit") or serializer.instance.business_unit
        self.assert_branch_access(unit.branch_id)
        self.assert_branch_permissions(unit.branch_id)
        try:
            with transaction.atomic():
                # Serialize setup changes with new orders for the same department.
                unit = BusinessUnit.objects.select_for_update().get(pk=unit.pk)
                if (
                    unit.organization_id != self.request.user.organization_id
                    or not restaurant_departments(BusinessUnit.objects.filter(pk=unit.pk)).exists()
                ):
                    raise PermissionDenied("This department is unavailable.")
                if not creating:
                    serializer.instance = self.queryset.model.objects.get(pk=serializer.instance.pk)
                self.check_write(serializer)
                record = serializer.save()
                record_audit(
                    action=f"restaurant_setup.{'created' if creating else 'updated'}",
                    entity_type=record._meta.model_name,
                    entity_id=record.pk,
                    actor=self.request.user,
                    request=self.request,
                    branch=unit.branch,
                    after={"department": str(unit.pk), "active": record.is_active},
                )
        except IntegrityError as exc:
            raise ValidationError(
                {"detail": "That table name or menu product already exists."}
            ) from exc

    def check_write(self, serializer):
        pass

    def perform_create(self, serializer):
        self._save(serializer, creating=True)

    def perform_update(self, serializer):
        self._save(serializer, creating=False)


class RestaurantTableViewSet(DepartmentSetupViewSet):
    queryset = RestaurantTable.objects.select_related("business_unit")
    serializer_class = RestaurantTableSerializer
    required_permissions_by_action = {
        "list": ("restaurant.orders.view",),
        "retrieve": ("restaurant.orders.view",),
    }

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .annotate(
                occupied=Exists(
                    occupied_orders(RestaurantOrder.objects.filter(table_id=OuterRef("pk")))
                )
            )
        )

    def check_write(self, serializer):
        table = serializer.instance
        if table is None:
            return
        data = serializer.validated_data
        if occupied_orders(table.orders.all()).exists() and (
            not data.get("is_active", table.is_active) or data.get("name", table.name) != table.name
        ):
            raise ValidationError({"detail": "An occupied table cannot be renamed or deactivated."})


class PricedItemInput(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    price = serializers.DecimalField(14, 2, min_value=Decimal("0.01"))
    cost_price = serializers.DecimalField(14, 2, min_value=Decimal("0"))


class IngredientInput(PricedItemInput):
    abbreviation = serializers.CharField(max_length=16)
    opening = serializers.DecimalField(12, 3, min_value=Decimal("0"), default=Decimal("0"))


STOCK_UNITS = {
    "kg": ("Kilogram", True),
    "g": ("Gram", True),
    "L": ("Litre", True),
    "ml": ("Millilitre", True),
    "pc": ("Piece", False),
}


class TransferInput(serializers.Serializer):
    product = serializers.UUIDField()
    quantity = serializers.DecimalField(12, 3, min_value=Decimal("0.001"))
    expected_kitchen = serializers.DecimalField(12, 3, min_value=Decimal("0"))
    direction = serializers.ChoiceField(["TO_STORE", "TO_KITCHEN"])


def balance(row):
    kitchens = list(row.kitchens.all())
    return row.quantity - sum(k.quantity for k in kitchens)


class RestaurantMenuEntryViewSet(DepartmentSetupViewSet):
    queryset = RestaurantMenuEntry.objects.select_related(
        "business_unit", "product"
    ).prefetch_related("ingredients__ingredient", "ingredients__unit")
    serializer_class = RestaurantMenuEntrySerializer
    required_permissions_by_action = {
        "add_ingredient": ("restaurant.setup.manage", "products.create", "products.view"),
        "add_dish": ("restaurant.setup.manage", "products.create", "products.view"),
        "kitchen_stock": ("inventory.view", "products.view"),
        "transfer_ingredient": ("inventory.view", "products.view", "inventory.transfer"),
    }

    def _department(self, value, lock=False):
        units = BusinessUnit.objects.filter(organization_id=self.request.user.organization_id)
        if lock:
            units = units.select_for_update()
        unit = get_object_or_404(restaurant_departments(units), pk=value)
        self.assert_branch_access(unit.branch_id)
        self.assert_branch_permissions(unit.branch_id)
        return unit

    @action(detail=False, methods=["post"], url_path="add-dish")
    @transaction.atomic
    def add_dish(self, request):
        unit = self._department(request.data.get("business_unit"), True)
        dish = PricedItemInput(data=request.data)
        dish.is_valid(raise_exception=True)
        if RestaurantMenuEntry.objects.filter(
            business_unit=unit, product__name__iexact=dish.validated_data["name"]
        ).exists():
            raise ValidationError({"name": "This dish is already on the department menu."})
        product = Product.objects.create(
            organization=unit.organization,
            sku=f"DISH-{uuid.uuid4().hex}",
            track_inventory=False,
            **dish.validated_data,
        )
        entry = self.get_serializer(
            data={
                "business_unit": str(unit.pk),
                "product": str(product.pk),
                "section": request.data.get("section", ""),
                "is_active": True,
                "ingredients": request.data.get("ingredients", []),
            }
        )
        entry.is_valid(raise_exception=True)
        self.perform_create(entry)
        return Response(entry.data, status=201)

    @action(detail=False, url_path="kitchen-stock")
    def kitchen_stock(self, request):
        unit = self._department(request.query_params.get("business_unit"))
        rows = (
            BranchStock.objects.filter(
                organization_id=unit.organization_id,
                branch_id=unit.branch_id,
                product__organization_id=unit.organization_id,
                product__is_active=True,
                product__track_inventory=True,
                product__deleted_at__isnull=True,
                product__unit__isnull=False,
                product__name__icontains=request.query_params.get("search", "").strip(),
            )
            .select_related("product__unit")
            .prefetch_related("kitchens")
            .order_by("product__name", "pk")
        )
        page = self.paginate_queryset(rows)
        data = []
        for row in page if page is not None else rows:
            own = next((k for k in row.kitchens.all() if k.department_id == unit.pk), None)
            data.append(
                {
                    "product": str(row.product_id),
                    "name": row.product.name,
                    "unit": row.product.unit.abbreviation,
                    "store": str(balance(row)),
                    "kitchen": str(own.quantity if own else 0),
                    "separate": own is not None,
                }
            )
        return self.get_paginated_response(data) if page is not None else Response(data)

    @action(detail=False, methods=["post"], url_path="transfer-ingredient")
    @transaction.atomic
    def transfer_ingredient(self, request):
        unit = self._department(request.data.get("business_unit"), True)
        transfer = TransferInput(data=request.data)
        transfer.is_valid(raise_exception=True)
        data = transfer.validated_data
        product = get_object_or_404(
            Product.objects.select_for_update(),
            pk=data["product"],
            organization_id=unit.organization_id,
        )
        qty = data["quantity"]
        validate_ingredient(product, unit.organization_id, qty)
        row = get_object_or_404(
            BranchStock.objects.select_for_update(),
            organization_id=unit.organization_id,
            branch_id=unit.branch_id,
            product=product,
        )
        own, _ = KitchenStock.objects.get_or_create(
            stock=row, department=unit, defaults={"quantity": Decimal(0)}
        )
        if own.quantity != data["expected_kitchen"]:
            raise ValidationError({"detail": "Kitchen stock changed. Refresh and try again."})
        inward = data["direction"] == "TO_KITCHEN"
        if qty > (balance(row) if inward else own.quantity):
            raise ValidationError({"detail": "Insufficient stock for this transfer."})
        own.quantity += qty if inward else -qty
        own.save(update_fields=["quantity"])
        result = {
            "department": str(unit.pk),
            "product": str(product.pk),
            "quantity": str(qty),
            "direction": data["direction"],
            "kitchen": str(own.quantity),
            "store": str(balance(row)),
        }
        record_audit(
            action="inventory.kitchen_transfer",
            entity_type="kitchen_stock",
            entity_id=own.pk,
            actor=request.user,
            request=request,
            branch=unit.branch,
            after=result,
        )
        return Response(result)

    @action(detail=False, methods=["post"], url_path="add-ingredient")
    @transaction.atomic
    def add_ingredient(self, request):
        department = self._department(request.data.get("business_unit"), True)
        item = IngredientInput(data=request.data)
        item.is_valid(raise_exception=True)
        data = dict(item.validated_data)
        opening = data.pop("opening")
        if opening and not user_has_permission_at_branch(
            request.user, "inventory.adjust", department.branch_id
        ):
            raise PermissionDenied("Opening stock requires inventory adjustment access.")
        org = department.organization
        abbreviation = data.pop("abbreviation")
        unit = Unit.objects.filter(organization=org, abbreviation__iexact=abbreviation).first()
        if unit is None:
            if abbreviation not in STOCK_UNITS:
                raise ValidationError(
                    {"detail": "Choose an existing stock unit or a standard unit."}
                )
            name, fraction = STOCK_UNITS[abbreviation]
            unit, _ = Unit.objects.get_or_create(
                organization=org,
                abbreviation=abbreviation,
                defaults={"name": name, "allows_fraction": fraction},
            )
        if Product.objects.filter(organization=org, name__iexact=data["name"]).exists():
            raise ValidationError(
                {"detail": "This product already exists. Check its stock unit in Products."}
            )
        product = Product.objects.create(
            organization=org, unit=unit, sku=f"ING-{uuid.uuid4().hex}", track_inventory=True, **data
        )
        if opening:
            validate_ingredient(product, org.pk, opening)
            apply_stock_movement(
                product=product,
                quantity=opening,
                branch=department.branch,
                movement_type=InventoryMovement.MovementType.OPENING_BALANCE,
                actor=request.user,
                request=request,
                unit_cost=product.cost_price,
                notes="Ingredient opening stock",
            )
        result = {
            "id": str(product.pk),
            "name": product.name,
            "unit_abbreviation": unit.abbreviation,
        }
        record_audit(
            action="restaurant_setup.ingredient_created",
            entity_type="product",
            entity_id=product.pk,
            actor=request.user,
            request=request,
            branch=department.branch,
            after=result,
        )
        return Response(result, status=201)
