import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from rest_framework import serializers

from modules.accounts.permissions import user_has_permission_at_branch
from modules.accounts.stations import allows_till, check_sale, restaurant, station
from modules.branches.models import Branch, CashMovement, CashSession, Till
from modules.branches.services import record_cash_movement
from modules.catalog.models import Product
from modules.core.audit import record_audit
from modules.core.serializers import OrganizationScopedSerializerMixin
from modules.inventory.models import InventoryMovement, StockAdjustment
from modules.inventory.services import apply_stock_movement, available_for_sale
from modules.organizations.models import BusinessUnit, Organization
from modules.payments.models import Payment
from modules.payments.serializers import PaymentSerializer
from modules.payments.services import complete_cash_payment

from .models import (
    RestaurantBill,
    RestaurantBillItem,
    RestaurantMenuEntry,
    RestaurantOrder,
    RestaurantOrderAddition,
    RestaurantOrderItem,
    RestaurantRecipeIngredient,
    RestaurantTable,
    Sale,
    SaleItem,
    SaleReturn,
    SaleReturnLine,
)
from .receipts import receipt_details
from .recipes import consume_recipe_ingredients, recipe_unit_cost
from .restaurant import active_order_items, occupied_orders, restaurant_departments
from .restaurant_bills import (
    bill_settlement_status,
    order_split_billing,
    sale_settlement_status,
)

# Money is handled to the cent everywhere. ROUND_HALF_UP is what a cashier's
# till and every Kenyan tax invoice expect; Python's default (banker's
# rounding) would drift from both.
QUANTUM = Decimal("0.01")
TOTAL_TOLERANCE = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    return value.quantize(QUANTUM, rounding=ROUND_HALF_UP)


def compute_line_money(product: Product, quantity: Decimal) -> dict:
    """Resolve one sale line's money from the catalogue."""
    gross = _money(product.price * quantity)
    tax_rate = product.tax_rate

    if tax_rate is None:
        return {
            "unit_price": _money(product.price),
            "unit_cost": _money(product.cost_price),
            "quantity": quantity,
            "subtotal": gross,
            "tax_amount": Decimal("0.00"),
            "tax_rate_name": "",
            "tax_rate_percent": None,
        }

    rate = tax_rate.rate / Decimal("100")
    if tax_rate.is_inclusive:
        tax_amount = _money(gross * rate / (Decimal("1") + rate))
        subtotal = gross - tax_amount
    else:
        subtotal = gross
        tax_amount = _money(subtotal * rate)

    return {
        "unit_price": _money(product.price),
        "unit_cost": _money(product.cost_price),
        "quantity": quantity,
        "subtotal": subtotal,
        "tax_amount": tax_amount,
        "tax_rate_name": tax_rate.name,
        "tax_rate_percent": tax_rate.rate,
    }


class SaleItemSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    organization_bound_fields = ("product",)
    quantity = serializers.DecimalField(max_digits=12, decimal_places=3, min_value=Decimal("0.001"))

    product_name = serializers.ReadOnlyField(source="product.name")
    line_total = serializers.SerializerMethodField()

    class Meta:
        model = SaleItem
        fields = (
            "id",
            "product",
            "product_name",
            "quantity",
            "unit_abbreviation",
            "unit_allows_fraction",
            "unit_price",
            "unit_cost",
            "subtotal",
            "tax_amount",
            "line_total",
            "tax_rate_name",
            "tax_rate_percent",
            "quantity_returned",
            "prepared_meal",
        )
        read_only_fields = (
            "unit_price",
            "unit_cost",
            "subtotal",
            "tax_amount",
            "tax_rate_name",
            "tax_rate_percent",
            "quantity_returned",
            "prepared_meal",
            "unit_abbreviation",
            "unit_allows_fraction",
        )

    def get_line_total(self, obj) -> Decimal:
        return obj.subtotal + obj.tax_amount


class SaleSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    organization_bound_fields = ("customer", "till")

    cash_received = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0"),
        required=False,
        write_only=True,
    )
    items = SaleItemSerializer(many=True)
    payments = PaymentSerializer(many=True, read_only=True)
    payment_status = serializers.SerializerMethodField()
    cashier_name = serializers.ReadOnlyField(source="cashier.username")
    customer_name = serializers.ReadOnlyField(source="customer.name")
    branch_name = serializers.ReadOnlyField(source="branch.name")
    business_unit = serializers.PrimaryKeyRelatedField(
        queryset=BusinessUnit.objects.all(), required=False, allow_null=True
    )
    business_unit_name = serializers.ReadOnlyField(source="business_unit.name")
    voided_by_name = serializers.ReadOnlyField(source="voided_by.username")
    client_reference = serializers.CharField(
        max_length=64,
        required=False,
        allow_blank=True,
        default="",
        help_text="Idempotency key: two requests with the same value produce one sale.",
    )
    branch = serializers.PrimaryKeyRelatedField(
        queryset=Branch.objects.all(), required=False, allow_null=True
    )
    till = serializers.PrimaryKeyRelatedField(
        queryset=Till.objects.all(),
        required=False,
        allow_null=True,
        help_text="Optional: the register this sale is rung on. The session open at "
        "that till, if any, is stamped by the server.",
    )

    class Meta:
        model = Sale
        fields = (
            "id",
            "sale_number",
            "client_reference",
            "cash_received",
            "cashier",
            "cashier_name",
            "organization",
            "branch",
            "branch_name",
            "business_unit",
            "business_unit_name",
            "till",
            "cash_session",
            "customer",
            "customer_name",
            "total_amount",
            "tax_amount",
            "discount_amount",
            "payment_method",
            "payment_status",
            "status",
            "voided_at",
            "voided_by",
            "voided_by_name",
            "void_reason",
            "payments",
            "items",
            "created_at",
        )
        read_only_fields = (
            "sale_number",
            "cashier",
            "organization",
            "cash_session",
            "total_amount",
            "tax_amount",
            "discount_amount",
            "status",
            "voided_at",
            "voided_by",
            "void_reason",
        )

    def get_payment_status(self, sale):
        """Display financial settlement separately from the sale lifecycle."""
        if sale.status == Sale.Status.VOIDED:
            return "VOIDED"
        payments = list(sale.payments.all())
        completed = [payment for payment in payments if payment.status == Payment.Status.COMPLETED]
        paid = sum((payment.amount for payment in completed), Decimal("0.00"))
        if completed and paid >= sale.total_amount:
            return "PAID"
        if any(payment.status == Payment.Status.PENDING for payment in payments):
            return "PENDING"
        if paid > 0:
            return "PARTIAL"
        if any(payment.status == Payment.Status.FAILED for payment in payments):
            return "FAILED"
        return "UNPAID"

    def validate_payment_method(self, value):
        if value not in {
            Sale.PaymentMethod.CASH,
            Sale.PaymentMethod.MPESA,
            Sale.PaymentMethod.SPLIT,
        }:
            raise serializers.ValidationError(
                "Only CASH, MPESA and SPLIT are supported at the POS."
            )
        return value

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("A sale must contain at least one item.")
        for item in value:
            product = item["product"]
            quantity = item["quantity"]
            if quantity < 1 and not (product.unit_id and product.unit.allows_fraction):
                raise serializers.ValidationError(
                    {"quantity": f"{product.name} must be sold in whole units."}
                )
            if quantity != quantity.quantize(Decimal("0.001")):
                raise serializers.ValidationError({"quantity": "Use at most three decimal places."})
        return value

    def validate_branch(self, branch):
        """A branch the caller may actually sell from."""
        if branch is None:
            return None
        user = self.request_user
        if user is None or not getattr(user, "is_authenticated", False):
            return branch

        if getattr(user, "is_superuser", False):
            return branch

        organization_id = getattr(user, "organization_id", None)
        if branch.organization_id != organization_id:
            raise serializers.ValidationError("That branch belongs to a different organization.")

        allowed = set(user.branch_access.values_list("branch_id", flat=True))
        if allowed and branch.pk not in allowed:
            raise serializers.ValidationError(
                "You are not posted to that branch, so you cannot sell from it."
            )
        return branch

    def validate_till(self, till):
        """A register the caller may actually work: same tenant, posted branch."""
        if till is None:
            return None
        user = self.request_user
        if user is None or not getattr(user, "is_authenticated", False):
            return till

        if getattr(user, "is_superuser", False):
            return till

        organization_id = getattr(user, "organization_id", None)
        if till.organization_id != organization_id:
            raise serializers.ValidationError("That till belongs to a different organization.")

        allowed = set(user.branch_access.values_list("branch_id", flat=True))
        if allowed and till.branch_id not in allowed:
            raise serializers.ValidationError(
                "You are not posted to that till's branch, so you cannot sell from it."
            )
        return till

    def validate(self, attrs):
        attrs = super().validate(attrs)
        till = attrs.get("till")
        branch = attrs.get("branch")
        employee = station(self.request_user)
        if employee and (
            not allows_till(employee, till) or branch != employee.branch
            or attrs.get("business_unit") != employee.assigned_unit
            or restaurant(employee) != bool(self.context.get("restaurant_order"))
        ):
            raise serializers.ValidationError("Use your assigned department and an allowed till.")
        if till is not None and branch is not None and till.branch_id != branch.pk:
            raise serializers.ValidationError(
                {"till": "That till is at a different branch than the one you selected."}
            )
        return attrs

    def _open_session_for_till(self, till):
        """The session open at this till, locked so a same-instant close cannot
        race: the sale either lands in the session before it is counted or it
        misses and belongs to the next shift. At most one row can match, by
        the till's partial unique constraint."""
        return (
            CashSession.objects.select_for_update()
            .filter(till_id=till.pk, status=CashSession.Status.OPEN)
            .first()
        )

    def _resolve_branch(self, cashier):
        """Where this sale happened.

        An explicit, permitted branch always wins. Otherwise the cashier's
        default branch, then the posting they flagged as default, then a single
        posting, then the organization's only branch. A head-office user in a
        multi-branch organization has to say which shop they are selling from
        rather than have real money attributed to a guess.
        """
        requested = self.validated_data.get("branch")
        if requested is not None:
            return requested

        user = self.request_user or cashier
        if user is None:
            return None

        if getattr(user, "default_branch", None) is not None:
            return user.default_branch

        postings = list(user.branch_access.select_related("branch").all())
        flagged = [posting.branch for posting in postings if posting.is_default]
        if flagged:
            return flagged[0]
        if len(postings) == 1:
            return postings[0].branch

        if not postings:
            from modules.branches.models import Branch

            organization_id = getattr(user, "organization_id", None)
            if organization_id is not None:
                branches = list(Branch.objects.filter(organization_id=organization_id)[:2])
                if len(branches) == 1:
                    return branches[0]
                if not branches:
                    # A business that never opened a branch record has nothing
                    # to attribute the sale to; the row stays unattributed
                    # rather than blocking the till.
                    return None

        raise serializers.ValidationError({"branch": "Select the branch this sale belongs to."})

    def _check_client_total_hint(self, computed_total: Decimal) -> None:
        client_total = self.initial_data.get("total_amount")
        if client_total is None:
            return
        try:
            hinted = Decimal(str(client_total))
        except InvalidOperation as exc:
            raise serializers.ValidationError(
                {"total_amount": "If sent, total_amount must be a number."}
            ) from exc
        if abs(hinted - computed_total) > TOTAL_TOLERANCE:
            raise serializers.ValidationError(
                {
                    "total_amount": (
                        f"Client total does not match the server-computed total "
                        f"of {computed_total}. Totals are calculated from the line items."
                    )
                }
            )

    @property
    def replayed(self) -> bool:
        """True when this request returned an existing sale instead of a new one."""
        return getattr(self, "_replayed", False)

    def _price_lines(self, items_data):
        lines = [compute_line_money(item["product"], item["quantity"]) for item in items_data]
        for item, line in zip(items_data, lines, strict=True):
            line["unit_abbreviation"] = (
                item["product"].unit.abbreviation if item["product"].unit_id else ""
            )
            line["unit_allows_fraction"] = bool(
                item["product"].unit_id and item["product"].unit.allows_fraction
            )
        return lines

    @transaction.atomic
    def create(self, validated_data):
        items_data = validated_data.pop("items")
        reference = validated_data.pop("client_reference", "")
        cashier = validated_data["cashier"]
        if reference:
            existing = Sale.objects.filter(
                organization_id=cashier.organization_id, client_reference=reference
            ).first()
            if existing is not None:
                check_sale(cashier, existing)
                self._replayed = True
                return existing
        cash_received = validated_data.pop("cash_received", None)

        lines = self._price_lines(items_data)
        subtotal = sum(line["subtotal"] for line in lines)
        tax_total = sum(line["tax_amount"] for line in lines)
        computed_total = subtotal + tax_total

        if (
            validated_data.get("payment_method") == Sale.PaymentMethod.CASH
            and cash_received is not None
            and cash_received < computed_total
        ):
            raise serializers.ValidationError({"cash_received": "Insufficient cash received."})
        self._check_client_total_hint(computed_total)

        # Sale numbers are generated by the server so every POS client,
        # including older deployed frontends, can create a sale safely.
        validated_data.pop("sale_number", None)
        sale_number = f"SALE-{timezone_now_stamp()}-{uuid.uuid4().hex[:8].upper()}"

        branch = self._resolve_branch(cashier)
        if branch is not None:
            branch = (
                Branch.objects.select_for_update().select_related("organization").get(pk=branch.pk)
            )
            from modules.branches.zreports import ensure_branch_day_not_finalized

            ensure_branch_day_not_finalized(branch)

        # A named register is the authority on where the sale happened and
        # which shift owns its cash. The session is resolved server-side — the
        # client cannot claim a session it does not have open at that till.
        till = validated_data.pop("till", None)
        cash_session = None
        if till is not None:
            branch = till.branch
            cash_session = self._open_session_for_till(till)
            if station(cashier) and (not cash_session or cash_session.opened_by_id != cashier.pk):
                raise serializers.ValidationError({"till": "Open your own shift first."})

        business_unit = validated_data.pop("business_unit", None)
        if business_unit is None and branch is not None:
            available_units = list(
                BusinessUnit.objects.filter(
                    organization_id=cashier.organization_id,
                    branch=branch,
                    is_active=True,
                ).order_by("id")
            )
            if len(available_units) == 1:
                business_unit = available_units[0]
            elif len(available_units) > 1:
                raise serializers.ValidationError(
                    {
                        "business_unit": (
                            "Select the department for this sale. This branch has "
                            "multiple active business units."
                        )
                    }
                )
        if business_unit is not None:
            if (
                business_unit.organization_id != cashier.organization_id
                or branch is None
                or business_unit.branch_id != branch.pk
                or not business_unit.is_active
            ):
                raise serializers.ValidationError(
                    {"business_unit": "Select an active department at the sale's branch."}
                )

        if (
            business_unit is not None
            and "restaurant_order" not in self.context
            and RestaurantRecipeIngredient.objects.filter(
                menu_entry__business_unit=business_unit,
                menu_entry__product_id__in=[item["product"].pk for item in items_data],
            ).exists()
        ):
            raise serializers.ValidationError(
                {"items": "Send recipe dishes through restaurant orders before billing."}
            )

        # The unique constraint remains the authority if two identical
        # requests race after the early replay lookup.
        payload = {
            **validated_data,
            "organization_id": cashier.organization_id,
            "branch": branch,
            "business_unit": business_unit,
            "till": till,
            "cash_session": cash_session,
        }

        try:
            with transaction.atomic():
                sale = Sale.objects.create(
                    **payload,
                    sale_number=sale_number,
                    client_reference=reference,
                    total_amount=computed_total,
                    tax_amount=tax_total,
                    cash_received=(
                        cash_received
                        if validated_data.get("payment_method") == Sale.PaymentMethod.CASH
                        else None
                    ),
                    receipt_details=receipt_details(cashier.organization, branch, till),
                )
        except IntegrityError:
            # Two retries raced. The loser reads the winner's sale and returns
            # it: same money, same stock movement, answered once.
            if not reference:
                raise
            replay = Sale.objects.filter(
                organization_id=cashier.organization_id, client_reference=reference
            ).first()
            if replay is None:
                raise
            check_sale(cashier, replay)
            self._replayed = True
            return replay

        if sale.payment_method == Sale.PaymentMethod.CASH:
            payment = complete_cash_payment(
                sale=sale, amount=computed_total, received_by=sale.cashier
            )
            # Cash is completed money: the sale is fully paid the moment this
            # leg exists, so this is where a cash sale earns its points. The
            # creation signal could not award yet — the payment did not exist
            # when the sale row was written.
            from modules.loyalty.services import award_sale_points_if_paid

            award_sale_points_if_paid(sale, actor=sale.cashier)
            record_audit(
                action="payment.completed",
                entity_type="payment",
                entity_id=payment.pk,
                actor=sale.cashier,
                request=self.context.get("request"),
                after={
                    "sale": str(sale.pk),
                    "method": payment.method,
                    "amount": str(payment.amount),
                    "status": payment.status,
                },
            )
            if cash_session is not None:
                # Cash in the drawer. Shift reconciliation only holds if the
                # drawer's ledger recorded it; M-Pesa never touches the drawer
                # and gets no movement here.
                record_cash_movement(
                    session=cash_session,
                    movement_type=CashMovement.Type.CASH_IN,
                    source=CashMovement.Source.SALE,
                    amount=computed_total,
                    reason=f"Sale {sale.sale_number}",
                    reference=sale.sale_number,
                    actor=sale.cashier,
                    request=self.context.get("request"),
                )

        for line in lines:
            line.pop("quantity")

        for item_data, line in zip(items_data, lines, strict=True):
            product = Product.objects.select_for_update().get(pk=item_data["product"].pk)
            quantity = item_data["quantity"]

            # Recipe meals consumed their ingredients when the kitchen ticket
            # was sent. The trusted line snapshot, not the current catalogue
            # flag or a client hint, prevents a second stock deduction.
            tracks_stock = product.track_inventory and not line.get("prepared_meal", False)
            if tracks_stock:
                available = available_for_sale(product, branch)
                if available < quantity:
                    raise serializers.ValidationError(
                        f"Insufficient stock for {product.name}. Available: {available}."
                    )

            SaleItem.objects.create(sale=sale, **item_data, **line)

            if tracks_stock:
                # For M-Pesa this is a reservation: the stock is held while the
                # customer completes the STK prompt and is released automatically
                # if the provider reports failure. Cash sales are immediately
                # completed, so the same movement is the final deduction.
                notes = f"Sale {sale.sale_number}" + (
                    " - M-Pesa pending reservation"
                    if sale.payment_method == Sale.PaymentMethod.MPESA
                    else ""
                )
                apply_stock_movement(
                    product=product,
                    quantity=-quantity,
                    movement_type=InventoryMovement.MovementType.SALE,
                    organization=sale.organization,
                    branch=branch,
                    business_unit=sale.business_unit,
                    reference_type="sale",
                    reference_id=sale.pk,
                    actor=sale.cashier,
                    unit_cost=line.get("unit_cost"),
                    notes=notes,
                    request=self.context.get("request"),
                    legacy_adjustment_type=StockAdjustment.AdjustmentType.ADJUST,
                )
                product.refresh_from_db()
                record_audit(
                    action="stock.adjusted",
                    entity_type="product",
                    entity_id=product.pk,
                    actor=sale.cashier,
                    request=self.context.get("request"),
                    after={"stock_level": product.stock_level},
                )

        record_audit(
            action="sale.created",
            entity_type="sale",
            entity_id=sale.pk,
            actor=sale.cashier,
            request=self.context.get("request"),
            after={
                "sale_number": sale.sale_number,
                "total_amount": str(sale.total_amount),
                "tax_amount": str(sale.tax_amount),
                "payment_method": sale.payment_method,
                "line_count": len(lines),
            },
        )

        return sale


def timezone_now_stamp():
    from django.utils import timezone

    return timezone.now().strftime("%Y%m%d%H%M%S")


class SaleReturnLineSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = SaleReturnLine
        fields = (
            "id",
            "sale_item",
            "product",
            "product_name",
            "original_quantity",
            "already_returned",
            "quantity",
            "unit_price",
            "line_amount",
            "restock",
        )
        read_only_fields = (
            "id",
            "product",
            "product_name",
            "original_quantity",
            "already_returned",
            "unit_price",
            "line_amount",
        )

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Return quantity must be greater than zero.")
        return value


class SaleReturnSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    lines = SaleReturnLineSerializer(many=True)
    sale_number = serializers.CharField(source="sale.sale_number", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    requested_by_name = serializers.CharField(source="requested_by.username", read_only=True)
    authorized_by_name = serializers.CharField(source="authorized_by.username", read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    organization_bound_fields = ("sale",)

    class Meta:
        model = SaleReturn
        fields = (
            "id",
            "number",
            "organization",
            "branch",
            "branch_name",
            "sale",
            "sale_number",
            "customer",
            "customer_name",
            "status",
            "reason",
            "notes",
            "refund_method",
            "refund_amount",
            "lines",
            "requested_by",
            "requested_by_name",
            "authorized_by",
            "authorized_by_name",
            "authorized_at",
            "completed_by",
            "completed_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "number",
            "organization",
            "branch",
            "branch_name",
            "sale_number",
            "customer",
            "customer_name",
            "status",
            "refund_amount",
            "requested_by",
            "requested_by_name",
            "authorized_by",
            "authorized_by_name",
            "authorized_at",
            "completed_by",
            "completed_at",
            "created_at",
            "updated_at",
        )

    def validate_sale(self, sale):
        if sale.status != Sale.Status.COMPLETED:
            raise serializers.ValidationError("Only a completed sale can be returned.")
        return sale

    def create(self, validated_data):
        lines = validated_data.pop("lines")
        if not lines:
            raise serializers.ValidationError({"lines": "Select at least one item to return."})
        sale = validated_data["sale"]
        check_sale(self.context["request"].user if "request" in self.context else None, sale)
        if sale.receipt_details.get("register") and (sale.customer_id or sale.discount_amount):
            remaining = {
                x.pk: x.quantity_returnable for x in sale.items.all() if x.quantity_returnable
            }
            requested = {line["sale_item"].pk: line["quantity"] for line in lines}
            if remaining != requested or len(lines) != len(requested):
                raise serializers.ValidationError(
                    {"lines": "Return the full member or discounted sale."}
                )
        built = []
        refund = Decimal("0.00")
        for line in lines:
            item = line["sale_item"]
            if item.sale_id != sale.pk:
                raise serializers.ValidationError(
                    {"lines": "A return line must belong to the original sale."}
                )
            qty = line["quantity"]
            returnable = item.quantity_returnable
            if qty > returnable:
                raise serializers.ValidationError(
                    {
                        "lines": (
                            f"Cannot return more than sold for {item.product.name}. "
                            f"Available to return: {returnable}."
                        )
                    }
                )
            unit_price = item.unit_price
            gross = item.subtotal + item.tax_amount
            # Cumulative rounding keeps successive partial refunds within the paid line.
            line_amount = _money(gross * returnable / item.quantity) - _money(
                gross * (returnable - qty) / item.quantity
            )
            refund += line_amount
            built.append(
                {
                    "sale_item": item,
                    "product": item.product,
                    "original_quantity": item.quantity,
                    "already_returned": item.quantity_returned,
                    "quantity": qty,
                    "unit_price": unit_price,
                    "line_amount": line_amount,
                    "restock": not item.prepared_meal and line.get("restock", True),
                }
            )

        sale_return = SaleReturn.objects.create(
            **validated_data,
            organization=sale.organization,
            branch=sale.branch,
            customer=sale.customer,
            refund_amount=refund,
        )
        SaleReturnLine.objects.bulk_create(
            SaleReturnLine(sale_return=sale_return, **data) for data in built
        )
        return sale_return


class RestaurantOrderItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    line_total = serializers.SerializerMethodField()

    class Meta:
        model = RestaurantOrderItem
        fields = (
            "id",
            "product",
            "product_name",
            "preparation_status",
            "addition",
            "quantity",
            "notes",
            "unit_price",
            "subtotal",
            "tax_amount",
            "tax_rate_name",
            "tax_rate_percent",
            "line_total",
            "ready_at",
            "served_at",
            "cancelled_at",
            "cancel_reason",
        )
        read_only_fields = (
            "id",
            "product_name",
            "preparation_status",
            "addition",
            "unit_price",
            "subtotal",
            "tax_amount",
            "tax_rate_name",
            "tax_rate_percent",
            "line_total",
            "ready_at",
            "served_at",
            "cancelled_at",
            "cancel_reason",
        )

    def get_line_total(self, obj):
        return obj.subtotal + obj.tax_amount


class RestaurantCheckoutSaleSerializer(SaleSerializer):
    """Only used internally with the server-held restaurant order snapshot.

    The sale creation path still owns inventory, cash ledger, audit and tax
    accounting. The order's quoted price and tax do not change at checkout.
    """

    def _bill_lines(self):
        """The order lines (or split-bill allocations) this sale is billing.

        Each entry is (order line, billed quantity, priced line, recipe snapshot).
        For a split bill the money columns come from the bill allocation, while
        unit price and tax metadata come from the original order line snapshot.
        """
        if "bill" in self.context:
            bill = self.context["bill"]
            entries = []
            for row in bill.lines.select_related("order_item__product").order_by("order_item_id"):
                line = row.order_item
                entries.append(
                    (
                        line,
                        row.quantity,
                        {
                            "unit_price": line.unit_price,
                            "subtotal": row.subtotal,
                            "tax_amount": row.tax_amount,
                            "tax_rate_name": line.tax_rate_name,
                            "tax_rate_percent": line.tax_rate_percent,
                        },
                        line.recipe_snapshot,
                    )
                )
            return entries
        order = self.context["restaurant_order"]
        return [
            (line, line.quantity, line, line.recipe_snapshot)
            for line in active_order_items(order).select_related("product").order_by("id")
        ]

    def _price_lines(self, items_data):
        lines = self._bill_lines()
        if len(lines) != len(items_data):
            raise serializers.ValidationError("The order lines do not match the bill.")
        priced = []
        for (line, expected_quantity, money_line, recipe_snapshot), item in zip(
            lines, items_data, strict=True
        ):
            if line.product_id != item["product"].pk or expected_quantity != item["quantity"]:
                raise serializers.ValidationError("The order lines do not match the bill.")
            if isinstance(money_line, dict):
                unit_price = money_line["unit_price"]
                subtotal = money_line["subtotal"]
                tax_amount = money_line["tax_amount"]
                tax_rate_name = money_line["tax_rate_name"]
                tax_rate_percent = money_line["tax_rate_percent"]
            else:
                unit_price = money_line.unit_price
                subtotal = money_line.subtotal
                tax_amount = money_line.tax_amount
                tax_rate_name = money_line.tax_rate_name
                tax_rate_percent = money_line.tax_rate_percent
            priced.append(
                {
                    "unit_price": unit_price,
                    "unit_cost": (
                        recipe_unit_cost(recipe_snapshot)
                        if recipe_snapshot
                        else _money(item["product"].cost_price)
                    ),
                    "prepared_meal": bool(recipe_snapshot),
                    "quantity": expected_quantity,
                    "subtotal": subtotal,
                    "tax_amount": tax_amount,
                    "tax_rate_name": tax_rate_name,
                    "tax_rate_percent": tax_rate_percent,
                }
            )
        return priced


class RestaurantCheckoutSerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(
        choices=(Sale.PaymentMethod.CASH, Sale.PaymentMethod.MPESA, Sale.PaymentMethod.SPLIT)
    )
    manual_confirmation = serializers.BooleanField(required=False, default=False)
    cash_received = serializers.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0"), required=False
    )
    till = serializers.PrimaryKeyRelatedField(queryset=Till.objects.all())

    def validate(self, attrs):
        order = self.context["restaurant_order"]
        bill = self.context.get("bill")
        total = bill.amount if bill is not None else order.total_amount
        till = attrs["till"]
        if (
            till.organization_id != order.organization_id
            or till.branch_id != order.branch_id
            or not till.is_active
        ):
            raise serializers.ValidationError({"till": "Choose an active till at this branch."})
        if attrs["manual_confirmation"] and attrs["payment_method"] != Sale.PaymentMethod.MPESA:
            raise serializers.ValidationError(
                {"manual_confirmation": "Manual confirmation is only available for M-Pesa."}
            )
        if attrs["payment_method"] == Sale.PaymentMethod.CASH:
            if attrs.get("cash_received", Decimal("-1")) < total:
                raise serializers.ValidationError(
                    {"cash_received": "Enter sufficient cash received."}
                )
        elif attrs["payment_method"] == Sale.PaymentMethod.SPLIT:
            if "cash_received" in attrs:
                raise serializers.ValidationError(
                    {"cash_received": "Record split-leg cash on the payment ledger, not here."}
                )
        elif "cash_received" in attrs:
            raise serializers.ValidationError({"cash_received": "Do not enter cash for M-Pesa."})
        elif not attrs["manual_confirmation"] and total != total.to_integral_value():
            raise serializers.ValidationError(
                {"payment_method": "STK requires whole shillings. Use cash or manual M-Pesa."}
            )
        return attrs


class RestaurantBillLineSerializer(serializers.ModelSerializer):
    order_item = serializers.IntegerField(source="order_item_id", read_only=True)
    product_name = serializers.CharField(source="order_item.product.name", read_only=True)

    class Meta:
        model = RestaurantBillItem
        fields = (
            "id",
            "order_item",
            "product_name",
            "quantity",
            "subtotal",
            "tax_amount",
            "amount",
        )
        read_only_fields = fields


class RestaurantBillSerializer(serializers.ModelSerializer):
    lines = RestaurantBillLineSerializer(many=True, read_only=True)
    billing = serializers.SerializerMethodField()

    class Meta:
        model = RestaurantBill
        fields = (
            "id",
            "order",
            "position",
            "customer_name",
            "subtotal",
            "tax_amount",
            "amount",
            "lines",
            "billing",
            "created_by",
            "created_at",
        )
        read_only_fields = fields

    def get_billing(self, bill):
        status, pending = bill_settlement_status(bill)
        result = {"status": status}
        if bill.sale_id is not None:
            sale = bill.sale
            result.update(sale_id=str(sale.pk), sale_number=sale.sale_number)
            result["payment_method"] = sale.payment_method
            result["pending_payment_id"] = str(pending.pk) if pending else None
        return result


class RestaurantBillLineInputSerializer(serializers.Serializer):
    item = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=2147483647)


class RestaurantBillInputSerializer(serializers.Serializer):
    customer_name = serializers.CharField(
        max_length=80, allow_blank=True, required=False, default=""
    )
    lines = RestaurantBillLineInputSerializer(many=True, allow_empty=False)


class RestaurantSplitBillSerializer(serializers.Serializer):
    """Create the split bills for a served, unbilled order.

    ``mode=ITEMS`` allocates explicit whole quantities to named bills;
    ``mode=EVEN`` spreads every active line across ``count`` bills.
    """

    mode = serializers.ChoiceField(choices=("ITEMS", "EVEN"), default="ITEMS")
    bills = RestaurantBillInputSerializer(many=True, required=False)
    count = serializers.IntegerField(min_value=2, max_value=20, required=False)

    def validate(self, attrs):
        mode = attrs["mode"]
        if mode == "ITEMS" and not attrs.get("bills"):
            raise serializers.ValidationError(
                {"bills": "Add at least one bill to split this order."}
            )
        if mode == "EVEN" and attrs.get("count") is None:
            raise serializers.ValidationError(
                {"count": "How many bills should the order be split into?"}
            )
        return attrs


class RestaurantOrderSerializer(OrganizationScopedSerializerMixin, serializers.ModelSerializer):
    organization_bound_fields = ("branch", "business_unit")
    billing = serializers.SerializerMethodField()
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all())
    business_unit = serializers.PrimaryKeyRelatedField(queryset=BusinessUnit.objects.all())
    client_reference = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    items = RestaurantOrderItemSerializer(many=True)
    table = serializers.PrimaryKeyRelatedField(
        queryset=RestaurantTable.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = RestaurantOrder
        fields = (
            "id",
            "order_number",
            "client_reference",
            "organization",
            "branch",
            "business_unit",
            "order_type",
            "table",
            "table_reference",
            "status",
            "revision",
            "subtotal_amount",
            "tax_amount",
            "total_amount",
            "items",
            "created_by",
            "created_at",
            "sent_at",
            "ready_at",
            "served_at",
            "cancelled_at",
            "cancel_reason",
            "billing",
        )
        read_only_fields = (
            "id",
            "order_number",
            "organization",
            "status",
            "revision",
            "subtotal_amount",
            "tax_amount",
            "total_amount",
            "created_by",
            "created_at",
            "sent_at",
            "ready_at",
            "served_at",
            "cancelled_at",
            "cancel_reason",
            "billing",
        )

    def get_billing(self, order):
        split = order_split_billing(order)
        if split is not None:
            if not user_has_permission_at_branch(self.request_user, "sales.view", order.branch_id):
                return {"status": split["status"], "split": True}
            return {
                "status": split["status"],
                "split": True,
                "bills": RestaurantBillSerializer(
                    split["bills"], many=True, context=self.context
                ).data,
            }
        if order.sale_id is None:
            return {"status": "UNBILLED"}
        sale = order.sale
        status, pending = sale_settlement_status(sale)
        result = {"status": status}
        if user_has_permission_at_branch(self.request_user, "sales.view", order.branch_id):
            result.update(
                sale_id=str(sale.pk),
                sale_number=sale.sale_number,
                payment_method=sale.payment_method,
                pending_payment_id=str(pending.pk) if pending else None,
            )
        return result

    def validate(self, attrs):
        attrs = super().validate(attrs)
        user = self.request_user
        branch = attrs.get("branch")
        unit = attrs.get("business_unit")
        employee = station(user)
        if employee and (not restaurant(employee) or unit != employee.assigned_unit):
            raise serializers.ValidationError("Use your assigned restaurant department.")
        order_type = attrs.get("order_type")
        table_reference = (attrs.get("table_reference") or "").strip()
        table = attrs.get("table")
        items = attrs.get("items") or []

        if not items:
            raise serializers.ValidationError({"items": "Add at least one order item."})
        if branch.organization_id != getattr(user, "organization_id", None):
            raise serializers.ValidationError({"branch": "Choose a branch in your organization."})
        if branch.organization.business_type not in {
            Organization.BusinessType.RESTAURANT,
            Organization.BusinessType.HYBRID,
        }:
            raise serializers.ValidationError(
                {"detail": "Restaurant orders are not enabled for this business."}
            )
        if not branch.is_active:
            raise serializers.ValidationError({"branch": "Choose an active branch."})
        if unit.organization_id != branch.organization_id or unit.branch_id != branch.pk:
            raise serializers.ValidationError(
                {"business_unit": "Choose a business unit belonging to the selected branch."}
            )
        if not unit.is_active or unit.unit_type not in {
            BusinessUnit.UnitType.RESTAURANT,
            BusinessUnit.UnitType.CAFE,
        }:
            raise serializers.ValidationError(
                {"business_unit": "Choose an active restaurant or cafe business unit."}
            )
        if table is not None and table.business_unit_id != unit.pk:
            raise serializers.ValidationError({"table": "Choose a table in this department."})
        if order_type != "DINE_IN" and (table_reference or table):
            raise serializers.ValidationError(
                {"table_reference": "Only dine-in orders can specify a table."}
            )

        for line in items:
            product = line["product"]
            if product.organization_id != branch.organization_id or not product.is_active:
                raise serializers.ValidationError(
                    {"items": "Every item must be an active product in your organization."}
                )
            if line["quantity"] < 1:
                raise serializers.ValidationError(
                    {"items": "Order quantities must be greater than zero."}
                )
        attrs["table_reference"] = table_reference
        return attrs

    @property
    def replayed(self):
        return getattr(self, "_replayed", False)

    def _replay(self, order, data, items):
        # References are organization-wide unique, but authorization is also
        # branch-scoped. Never reveal a conflicting order from another scope.
        if (
            order.branch_id != data["branch"].pk
            or order.business_unit_id != data["business_unit"].pk
            or order.order_type != data["order_type"]
            or (data.get("table") is not None and order.table_id != data["table"].pk)
            or (
                data.get("table") is None
                and order.table_reference.casefold() != data.get("table_reference", "").casefold()
            )
        ):
            raise serializers.ValidationError(
                {"client_reference": "This reference is unavailable for the requested order."}
            )
        expected = sorted(
            (str(line["product"].pk), line["quantity"], line.get("notes", "")) for line in items
        )
        actual = sorted(
            (str(line.product_id), line.quantity, line.notes)
            for line in order.items.filter(addition__isnull=True)
        )
        if expected != actual:
            raise serializers.ValidationError(
                {"client_reference": "This reference is unavailable for the requested order."}
            )
        self._replayed = True
        return order

    @transaction.atomic
    def create(self, validated_data):
        items_data = validated_data.pop("items")
        reference = validated_data.pop("client_reference", "")
        user = self.request_user
        # The department lock makes table assignment and menu edits serialize.
        # Recheck the retry *after* acquiring it, before rejecting occupancy.
        unit = BusinessUnit.objects.select_for_update().get(pk=validated_data["business_unit"].pk)
        if reference:
            existing = RestaurantOrder.objects.filter(
                organization=user.organization, client_reference=reference
            ).first()
            if existing is not None:
                return self._replay(existing, validated_data, items_data)

        if not restaurant_departments(BusinessUnit.objects.filter(pk=unit.pk)).exists():
            raise serializers.ValidationError({"business_unit": "This department is unavailable."})

        if validated_data["order_type"] == RestaurantOrder.OrderType.DINE_IN and (
            validated_data.get("table") or validated_data.get("table_reference")
        ):
            table = validated_data.get("table")
            table_query = RestaurantTable.objects.filter(business_unit=unit, is_active=True)
            if table is not None:
                table_query = table_query.filter(pk=table.pk)
            else:
                table_query = table_query.filter(name__iexact=validated_data["table_reference"])
            table = table_query.first()
            if table is None:
                raise serializers.ValidationError({"table_reference": "Choose an active table."})
            if occupied_orders(table.orders.all()).exists():
                raise serializers.ValidationError({"table_reference": "This table is occupied."})
            validated_data["table"] = table
            validated_data["table_reference"] = table.name

        product_ids = {line["product"].pk for line in items_data}
        enabled = set(
            RestaurantMenuEntry.objects.filter(
                business_unit=unit,
                is_active=True,
                product_id__in=product_ids,
                product__organization_id=unit.organization_id,
                product__is_active=True,
                product__deleted_at__isnull=True,
            ).values_list("product_id", flat=True)
        )
        if product_ids != enabled:
            raise serializers.ValidationError(
                {"items": "Every item must be on this department's active menu."}
            )

        priced_lines = [
            compute_line_money(line["product"], line["quantity"]) for line in items_data
        ]
        subtotal = sum((line["subtotal"] for line in priced_lines), Decimal("0.00"))
        tax_total = sum((line["tax_amount"] for line in priced_lines), Decimal("0.00"))
        try:
            with transaction.atomic():
                order = RestaurantOrder.objects.create(
                    **validated_data,
                    organization=user.organization,
                    created_by=user,
                    client_reference=reference,
                    subtotal_amount=subtotal,
                    tax_amount=tax_total,
                    total_amount=subtotal + tax_total,
                )
        except IntegrityError:
            if not reference:
                raise
            existing = RestaurantOrder.objects.filter(
                organization=user.organization, client_reference=reference
            ).first()
            if existing is None:
                raise
            return self._replay(existing, validated_data, items_data)
        for item_data, priced in zip(items_data, priced_lines, strict=True):
            RestaurantOrderItem.objects.create(
                order=order,
                product=item_data["product"],
                quantity=item_data["quantity"],
                notes=item_data.get("notes", ""),
                unit_price=priced["unit_price"],
                subtotal=priced["subtotal"],
                tax_amount=priced["tax_amount"],
                tax_rate_name=priced["tax_rate_name"],
                tax_rate_percent=priced["tax_rate_percent"],
            )
        return order


class RestaurantRevisionSerializer(serializers.Serializer):
    revision = serializers.IntegerField(min_value=0, required=False)


def require_order_revision(order, data):
    """Old clients may act on original orders only; additions require a fresh revision."""
    serializer = RestaurantRevisionSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    revision = serializer.validated_data.get("revision")
    if revision is None and order.revision == 0:
        return
    if revision != order.revision:
        raise serializers.ValidationError(
            {"revision": "Order items changed. Refresh the order and try again."}
        )


class AdditionLineSerializer(serializers.Serializer):
    product = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=2147483647)
    notes = serializers.CharField(max_length=255, allow_blank=True, required=False, default="")


class RestaurantOrderAdditionSerializer(serializers.Serializer):
    client_reference = serializers.CharField(max_length=64)
    revision = serializers.IntegerField(min_value=0)
    expected_status = serializers.ChoiceField(choices=RestaurantOrder.Status.choices)
    items = AdditionLineSerializer(many=True, allow_empty=False, max_length=100)

    def append(self, order, *, request):
        """Order is already locked. Replay before checking current state/revision."""
        data = self.validated_data
        rows = data["items"]
        replay = order.additions.filter(client_reference=data["client_reference"]).first()
        if replay:
            expected = sorted((str(row["product"]), row["quantity"], row["notes"]) for row in rows)
            actual = sorted(
                (str(row.product_id), row.quantity, row.notes) for row in replay.items.all()
            )
            if expected != actual:
                raise serializers.ValidationError(
                    {"client_reference": "This reference belongs to different items."}
                )
            return True

        if order.sale_id is not None or order.status == RestaurantOrder.Status.CANCELLED:
            raise serializers.ValidationError({"detail": "This order is billed or cancelled."})
        if order.bills.exists():
            raise serializers.ValidationError(
                {"detail": "Clear the split bills before adding items to this order."}
            )
        if data["revision"] != order.revision or data["expected_status"] != order.status:
            raise serializers.ValidationError(
                {"revision": "Order changed. Refresh and reopen the order before adding items."}
            )
        if order.items.count() + len(rows) > 500:
            raise serializers.ValidationError({"items": "An order can have at most 500 lines."})

        # Serialize with menu and recipe edits before selecting current products.
        unit = BusinessUnit.objects.select_for_update().get(pk=order.business_unit_id)
        if (
            unit.branch_id != order.branch_id
            or unit.organization_id != order.organization_id
            or not restaurant_departments(BusinessUnit.objects.filter(pk=unit.pk)).exists()
        ):
            raise serializers.ValidationError({"business_unit": "This department is unavailable."})
        ids = {row["product"] for row in rows}
        products = {
            product.pk: product
            for product in Product.objects.filter(
                pk__in=ids,
                organization_id=order.organization_id,
                is_active=True,
                restaurant_menu_entries__business_unit=unit,
                restaurant_menu_entries__is_active=True,
            ).select_related("tax_rate")
        }
        if set(products) != ids:
            raise serializers.ValidationError(
                {"items": "Every additional item must be on this department's active menu."}
            )

        prices = [compute_line_money(products[row["product"]], row["quantity"]) for row in rows]
        subtotal = order.subtotal_amount + sum(price["subtotal"] for price in prices)
        tax = order.tax_amount + sum(price["tax_amount"] for price in prices)
        if not Decimal("0") < subtotal + tax <= Decimal("99999999.99"):
            raise serializers.ValidationError(
                {"items": "The resulting order total cannot be billed."}
            )

        before = {
            "status": order.status,
            "revision": order.revision,
            "total": str(order.total_amount),
        }
        is_draft = order.status == RestaurantOrder.Status.OPEN
        state = RestaurantOrder.Status.OPEN if is_draft else RestaurantOrder.Status.SENT
        addition = RestaurantOrderAddition.objects.create(
            order=order, client_reference=data["client_reference"], created_by=request.user
        )
        lines = RestaurantOrderItem.objects.bulk_create(
            [
                RestaurantOrderItem(
                    order=order,
                    addition=addition,
                    preparation_status=state,
                    product_id=row["product"],
                    quantity=row["quantity"],
                    notes=row["notes"],
                    unit_price=price["unit_price"],
                    subtotal=price["subtotal"],
                    tax_amount=price["tax_amount"],
                    tax_rate_name=price["tax_rate_name"],
                    tax_rate_percent=price["tax_rate_percent"],
                )
                for row, price in zip(rows, prices, strict=True)
            ]
        )
        if not is_draft:
            consume_recipe_ingredients(order, request=request, lines=lines, addition=addition)
            # Earlier READY/SERVED lines remain untouched. Reopening a served
            # tab is permissible only while there is no linked bill.
            if order.status != RestaurantOrder.Status.SENT:
                from django.utils import timezone

                order.sent_at = timezone.now()
            order.ready_at = None
            order.served_at = None
        order.status = state
        order.revision += 1
        order.subtotal_amount = subtotal
        order.tax_amount = tax
        order.total_amount = subtotal + tax
        order.save(
            update_fields=[
                "status",
                "revision",
                "subtotal_amount",
                "tax_amount",
                "total_amount",
                "sent_at",
                "ready_at",
                "served_at",
                "updated_at",
            ]
        )
        record_audit(
            action="restaurant_order.items_added",
            entity_type="restaurant_order",
            entity_id=order.pk,
            actor=request.user,
            request=request,
            branch=order.branch,
            before=before,
            after={
                "addition": str(addition.pk),
                "status": order.status,
                "revision": order.revision,
                "total": str(order.total_amount),
                "line_count": len(lines),
            },
        )
        return False


class RestaurantMenuItemSerializer(serializers.ModelSerializer):
    """Only the catalogue fields a waiter needs; no costs, stock or price history."""

    section = serializers.CharField(read_only=True)

    class Meta:
        model = Product
        fields = ("id", "name", "sku", "price", "section")
        read_only_fields = fields


class KitchenOrderItemSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = RestaurantOrderItem
        fields = (
            "id",
            "product_name",
            "quantity",
            "notes",
            "addition",
            "preparation_status",
            "ready_at",
            "served_at",
        )
        read_only_fields = fields


class KitchenOrderSerializer(serializers.ModelSerializer):
    """Preparation tickets never expose order prices, payments or customer data."""

    items = serializers.SerializerMethodField()

    def get_items(self, order):
        # The kitchen sees only lines for the current preparation/service
        # round, never previously served dishes.
        lines = [item for item in order.items.all() if item.preparation_status == order.status]
        return KitchenOrderItemSerializer(lines, many=True).data

    class Meta:
        model = RestaurantOrder
        fields = (
            "id",
            "order_number",
            "branch",
            "business_unit",
            "order_type",
            "table_reference",
            "status",
            "revision",
            "created_at",
            "sent_at",
            "ready_at",
            "items",
        )
        read_only_fields = fields
