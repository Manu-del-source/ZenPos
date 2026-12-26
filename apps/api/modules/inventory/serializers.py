from decimal import Decimal

from django.db import IntegrityError, transaction
from rest_framework import serializers

from modules.branches.models import Branch
from modules.catalog.models import Product
from modules.core.audit import record_audit, snapshot
from modules.core.serializers import OrganizationScopedSerializerMixin

from .models import (
    InventoryMovement,
    StockAdjustment,
    StockCount,
    StockCountLine,
    StockTransfer,
    StockTransferLine,
)
from .services import ADJUSTMENT_TO_MOVEMENT, apply_stock_movement, post_stock_count


class StockAdjustmentSerializer(
    OrganizationScopedSerializerMixin, serializers.ModelSerializer
):
    """One recorded stock change, at one branch or organization-wide.

    A branch-scoped adjustment names its branch and is authorized against the
    caller's ``inventory.adjust`` grant *at that branch*. An organization-wide
    adjustment has no branch and stays restricted to callers whose grant is not
    branch-restricted; it must be asked for explicitly with
    ``scope="organization"`` so a missing branch can never silently become a
    head-office write.
    """

    # Without this, a user could move stock on another organization's product or
    # branch by sending its id: the queryset scoping stops them reading it, not
    # writing to it.
    organization_bound_fields = ("product", "branch")

    product_name = serializers.ReadOnlyField(source="product.name")
    branch_name = serializers.ReadOnlyField(source="branch.name")
    user_name = serializers.ReadOnlyField(source="user.username")
    scope = serializers.ChoiceField(
        choices=("branch", "organization"), required=False, write_only=True
    )

    class Meta:
        model = StockAdjustment
        fields = (
            "id",
            "product",
            "product_name",
            "branch",
            "branch_name",
            "user",
            "user_name",
            "quantity",
            "type",
            "notes",
            "idempotency_key",
            "scope",
            "created_at",
        )
        read_only_fields = ("user",)
        # A repeated idempotency key is not an error: ``create`` returns the
        # adjustment already recorded. The partial unique constraint still
        # guards the race, so the automatic unique-together validator is
        # replaced by that explicit replay.
        validators = []

    def validate(self, attrs):
        attrs = super().validate(attrs)
        scope = attrs.get("scope")
        product = attrs.get("product") or getattr(self.instance, "product", None)
        branch = attrs.get("branch") or getattr(self.instance, "branch", None)

        if product is None:
            raise serializers.ValidationError(
                {"product": "Choose the product whose stock is changing."}
            )
        if branch is None:
            if self.instance is None and scope != "organization":
                raise serializers.ValidationError(
                    {"branch": self._missing_branch_message()}
                )
        else:
            if branch.organization_id != product.organization_id:
                raise serializers.ValidationError(
                    {"branch": "The branch and the product belong to different organizations."}
                )
            attrs["scope"] = "branch"

        quantity = attrs.get("quantity")
        if quantity is not None and quantity == 0:
            raise serializers.ValidationError(
                {"quantity": "A stock adjustment cannot be zero."}
            )
        return attrs

    def _missing_branch_message(self) -> str:
        """Say which branch to send, not just that one is missing."""
        message = "Choose the branch whose stock is changing."
        user = self.request_user
        if getattr(user, "is_authenticated", False):
            postings = list(user.branch_access.select_related("branch")[:2])
            if len(postings) == 1:
                message += (
                    f" Your only branch is {postings[0].branch.name}; send its id as branch."
                )
            elif not postings:
                message += (
                    " You are not posted to a branch, so only an organization-wide "
                    'adjustment is possible, and it requires scope="organization".'
                )
        return (
            message
            + ' A stock change without a branch is organization-wide and requires '
            'scope="organization".'
        )

    @transaction.atomic
    def create(self, validated_data):
        """Record the adjustment and apply it to stock as one unit of work.

        The product row is locked for the duration so two concurrent
        adjustments cannot interleave and lose an update. The ledger row is
        written inside the same transaction: if the stock write fails, the
        record of the attempt fails with it. A repeated ``idempotency_key``
        returns the adjustment already recorded instead of moving stock again.
        """
        request = self.context["request"]
        user = request.user
        validated_data.pop("scope", None)
        idempotency_key = (validated_data.pop("idempotency_key", "") or "").strip()[:64]
        product = Product.objects.select_for_update().get(pk=validated_data["product"].pk)
        quantity = validated_data["quantity"]
        adj_type = validated_data["type"]
        notes = validated_data.get("notes", "") or ""
        branch = validated_data.get("branch")

        if idempotency_key:
            recorded = StockAdjustment.objects.filter(
                product=product,
                branch=branch,
                idempotency_key=idempotency_key,
            ).first()
            if recorded is not None:
                return recorded

        before = snapshot(product, ("stock_level",))
        try:
            # One savepoint around both writes: if the unique constraint wins a
            # race against this request, the stock movement is rolled back with
            # the adjustment and the winner's row is returned instead.
            with transaction.atomic():
                apply_stock_movement(
                    product=product,
                    quantity=Decimal(quantity),
                    movement_type=ADJUSTMENT_TO_MOVEMENT[adj_type],
                    organization=product.organization,
                    branch=branch,
                    reference_type="adjustment",
                    reference_id=idempotency_key,
                    actor=user,
                    notes=notes,
                    allow_negative=True,
                    request=request,
                )
                adjustment = StockAdjustment.objects.create(
                    product=product,
                    branch=branch,
                    user=user,
                    quantity=quantity,
                    type=adj_type,
                    notes=notes,
                    idempotency_key=idempotency_key,
                )
        except IntegrityError:
            if not idempotency_key:
                raise
            recorded = StockAdjustment.objects.filter(
                product=product, branch=branch, idempotency_key=idempotency_key
            ).first()
            if recorded is not None:
                return recorded
            raise
        product.refresh_from_db()
        record_audit(
            action="stock.adjusted",
            entity_type="product",
            entity_id=product.pk,
            actor=user,
            request=request,
            branch=branch,
            before=before,
            after={
                "stock_level": product.stock_level,
                "branch": str(branch.pk) if branch is not None else None,
                "scope": "branch" if branch is not None else "organization",
            },
        )
        return adjustment


class OpeningStockSerializer(serializers.Serializer):
    """The payload that opens a product's stock at one branch.

    ``reference`` is the client's idempotency key: send the same value when a
    request is retried and the server answers with the movement it already
    wrote instead of adding the stock twice.
    """

    product = serializers.PrimaryKeyRelatedField(queryset=Product.objects.all())
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all())
    quantity = serializers.DecimalField(max_digits=12, decimal_places=3)
    reason = serializers.CharField(
        required=False, allow_blank=True, max_length=255, default="Opening stock"
    )
    reference = serializers.CharField(
        required=False, allow_blank=True, max_length=64, default=""
    )

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Opening stock must be greater than zero.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        request = self.context.get("request")
        organization_id = getattr(getattr(request, "user", None), "organization_id", None)
        if organization_id is None:
            raise serializers.ValidationError(
                {"detail": "You do not belong to an organization."}
            )
        if attrs["product"].organization_id != organization_id:
            raise serializers.ValidationError(
                {"product": "That product belongs to a different organization."}
            )
        if attrs["branch"].organization_id != organization_id:
            raise serializers.ValidationError(
                {"branch": "That branch belongs to a different organization."}
            )
        return attrs


class InventoryMovementSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    business_unit_name = serializers.CharField(source="business_unit.name", read_only=True)
    actor_name = serializers.CharField(source="actor.username", read_only=True)

    class Meta:
        model = InventoryMovement
        fields = (
            "id",
            "organization",
            "branch",
            "branch_name",
            "business_unit",
            "business_unit_name",
            "product",
            "product_name",
            "quantity",
            "movement_type",
            "reference_type",
            "reference_id",
            "actor",
            "actor_name",
            "quantity_before",
            "quantity_after",
            "unit_cost",
            "notes",
            "created_at",
        )
        read_only_fields = fields


class StockTransferLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = StockTransferLine
        fields = (
            "id",
            "product",
            "product_name",
            "requested_quantity",
            "approved_quantity",
            "dispatched_quantity",
            "received_quantity",
        )
        read_only_fields = (
            "id",
            "product_name",
            "approved_quantity",
            "dispatched_quantity",
            "received_quantity",
        )

    def validate_requested_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Quantity must be greater than zero.")
        return value


class StockTransferSerializer(
    OrganizationScopedSerializerMixin, serializers.ModelSerializer
):
    lines = StockTransferLineSerializer(many=True, required=False)
    source_branch_name = serializers.CharField(source="source_branch.name", read_only=True)
    destination_branch_name = serializers.CharField(
        source="destination_branch.name", read_only=True
    )
    requested_by_name = serializers.CharField(source="requested_by.username", read_only=True)
    approved_by_name = serializers.CharField(source="approved_by.username", read_only=True)
    dispatched_by_name = serializers.CharField(
        source="dispatched_by.username", read_only=True
    )
    received_by_name = serializers.CharField(source="received_by.username", read_only=True)

    organization_bound_fields = ("source_branch", "destination_branch")

    class Meta:
        model = StockTransfer
        fields = (
            "id",
            "number",
            "organization",
            "source_branch",
            "source_branch_name",
            "destination_branch",
            "destination_branch_name",
            "status",
            "notes",
            "lines",
            "requested_by",
            "requested_by_name",
            "requested_at",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "dispatched_by",
            "dispatched_by_name",
            "dispatched_at",
            "received_by",
            "received_by_name",
            "received_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "number",
            "organization",
            "status",
            "requested_by",
            "requested_by_name",
            "requested_at",
            "approved_by",
            "approved_by_name",
            "approved_at",
            "dispatched_by",
            "dispatched_by_name",
            "dispatched_at",
            "received_by",
            "received_by_name",
            "received_at",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        source = attrs.get("source_branch") or getattr(self.instance, "source_branch", None)
        dest = attrs.get("destination_branch") or getattr(
            self.instance, "destination_branch", None
        )
        if source is not None and dest is not None and source.pk == dest.pk:
            raise serializers.ValidationError(
                {"destination_branch": "Source and destination must be different branches."}
            )
        return attrs

    def validate_lines(self, lines):
        if self.instance is not None and not self.instance.is_editable():
            raise serializers.ValidationError(
                "Line items can only be changed while the transfer is a draft."
            )
        user = self.request_user
        org_id = getattr(user, "organization_id", None)
        if org_id is not None and not getattr(user, "is_superuser", False):
            for index, line in enumerate(lines):
                product = line.get("product")
                if product is not None and (
                    product.organization_id != org_id or product.deleted_at is not None
                ):
                    raise serializers.ValidationError(
                        {
                            index: {
                                "product": "That product belongs to a different "
                                "organization or has been archived."
                            }
                        }
                    )
        return lines

    def create(self, validated_data):
        lines = validated_data.pop("lines", [])
        if not lines:
            raise serializers.ValidationError(
                {"lines": "A transfer needs at least one line."}
            )
        transfer = StockTransfer.objects.create(**validated_data)
        StockTransferLine.objects.bulk_create(
            [
                StockTransferLine(
                    transfer=transfer,
                    product=line["product"],
                    requested_quantity=line["requested_quantity"],
                )
                for line in lines
            ]
        )
        return transfer

    def update(self, instance, validated_data):
        if not instance.is_editable() and validated_data:
            raise serializers.ValidationError(
                {"detail": "Only draft transfers can be edited."}
            )
        lines = validated_data.pop("lines", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save(
            update_fields=[*validated_data.keys(), "updated_at"]
            if validated_data
            else None
        )

        if lines is not None:
            instance.lines.all().delete()
            StockTransferLine.objects.bulk_create(
                [
                    StockTransferLine(
                        transfer=instance,
                        product=line["product"],
                        requested_quantity=line["requested_quantity"],
                    )
                    for line in lines
                ]
            )
        return instance


class StockCountLineSerializer(serializers.ModelSerializer):
    """A count line as the back office reads it.

    ``variance_cost`` is the variance valued at the product's *current* cost
    column: a convenience for sizing the hit (or windfall), not a second
    source of cost truth — the ledger keeps the per-movement costs.
    """

    product_name = serializers.CharField(source="product.name", read_only=True)
    product_sku = serializers.CharField(source="product.sku", read_only=True)
    product_unit = serializers.CharField(
        source="product.unit.abbreviation", read_only=True, default=""
    )
    product_barcodes = serializers.SlugRelatedField(
        source="product.barcodes", slug_field="barcode", many=True, read_only=True
    )
    variance_cost = serializers.SerializerMethodField()

    class Meta:
        model = StockCountLine
        fields = (
            "id",
            "product",
            "product_name",
            "product_sku",
            "product_unit",
            "product_barcodes",
            "book_quantity",
            "counted_quantity",
            "variance",
            "variance_reason",
            "variance_cost",
        )
        read_only_fields = fields

    def get_variance_cost(self, obj):
        if obj.product is None or obj.variance == 0:
            return Decimal("0.00")
        return (obj.variance * obj.product.cost_price).quantize(Decimal("0.01"))


class StockCountReadSerializer(serializers.ModelSerializer):
    """The posted count: header plus every line, read-only.

    There is no update or delete anywhere in this module — a count is a fact
    with a correction attached, and correcting the correction is a new count.
    """

    branch_name = serializers.CharField(source="branch.name", read_only=True)
    organization_name = serializers.CharField(
        source="organization.name", read_only=True
    )
    counted_by_name = serializers.SerializerMethodField()
    lines = StockCountLineSerializer(many=True, read_only=True)

    class Meta:
        model = StockCount
        fields = (
            "id",
            "number",
            "organization_name",
            "branch",
            "branch_name",
            "counted_at",
            "counted_by",
            "counted_by_name",
            "notes",
            "lines",
            "created_at",
        )
        read_only_fields = fields

    def get_counted_by_name(self, obj):
        return obj.counted_by.get_username() if obj.counted_by_id else ""


class StockCountItemSerializer(serializers.Serializer):
    """One line of the count payload: what the shelf physically held."""

    product = serializers.PrimaryKeyRelatedField(queryset=Product.objects.all())
    counted_quantity = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0")
    )
    variance_reason = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=255, trim_whitespace=True
    )


class StockCountWriteSerializer(OrganizationScopedSerializerMixin, serializers.Serializer):
    """The count as the floor staff sends it: a branch and the shelf.

    No header fields are client-shaped. The organization comes from the
    branch (which is tenant-scoped and validated), the number is generated,
    the book quantities are read from the ledger, and the counted-by is the
    signed-in user — a client cannot claim a count for someone else.
    """

    organization_bound_fields = ("branch",)

    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all())
    counts = StockCountItemSerializer(many=True, allow_empty=False)
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=1000)
    client_key = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        organization_id = getattr(self.request_user, "organization_id", None)
        if organization_id is not None and not getattr(
            self.request_user, "is_superuser", False
        ):
            for item in attrs["counts"]:
                if item["product"].organization_id != organization_id:
                    raise serializers.ValidationError(
                        {"counts": "That record belongs to a different organization."}
                    )
        seen = set()
        for item in attrs["counts"]:
            if item["product"].pk in seen:
                raise serializers.ValidationError(
                    {"counts": "The same product appears more than once in one count."}
                )
            seen.add(item["product"].pk)
        return attrs

    def create(self, validated_data):
        request = self.context["request"]
        branch = validated_data["branch"]
        return post_stock_count(
            organization=branch.organization,
            branch=branch,
            counts=[
                (
                    item["product"],
                    item["counted_quantity"],
                    item.get("variance_reason", ""),
                )
                for item in validated_data["counts"]
            ],
            actor=getattr(request, "user", None),
            request=request,
            notes=validated_data.get("notes", ""),
            client_key=validated_data.get("client_key"),
        )

    def to_representation(self, instance):
        """The posted count speaks in the read shape: lines, not payload."""
        return StockCountReadSerializer(instance, context=self.context).data
