"""Department-scoped table and menu management."""

import uuid

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef
from rest_framework import mixins, serializers, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError

from modules.catalog.models import Product
from modules.core.audit import record_audit
from modules.core.mixins import BranchScopedMixin
from modules.organizations.models import BusinessUnit

from .models import RestaurantMenuEntry, RestaurantOrder, RestaurantTable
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


class RestaurantMenuEntrySerializer(DepartmentSerializer):
    product = serializers.PrimaryKeyRelatedField(queryset=Product.all_objects.all())
    product_name = serializers.CharField(source="product.name", read_only=True)
    sku = serializers.CharField(source="product.sku", read_only=True)
    price = serializers.DecimalField(
        source="product.price", max_digits=14, decimal_places=2, read_only=True
    )
    product_available = serializers.SerializerMethodField()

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


class RestaurantMenuEntryViewSet(DepartmentSetupViewSet):
    queryset = RestaurantMenuEntry.objects.select_related("business_unit", "product")
    serializer_class = RestaurantMenuEntrySerializer
