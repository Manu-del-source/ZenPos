from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from modules.core.models import BaseModel


class Sale(models.Model):
    """A completed sale.

    Money columns are computed by the server from the catalogue at sale time;
    the request body can only disagree with them, never set them.

    ``branch`` and ``organization`` are denormalised onto the sale so branch
    scoping and branch reporting do not have to join through the cashier on
    every query. ``organization`` is nullable only for rows written before
    multi-tenancy reached this table; every sale created through the API has
    one.

    ``client_reference`` is the POS-supplied idempotency key. A cashier whose
    connection drops mid-checkout retries with the same reference, and the
    unique ``(organization, client_reference)`` constraint — not a frontend
    guard — is what stops the retry from becoming a second sale with a second
    stock movement.
    """

    class PaymentMethod(models.TextChoices):
        CASH = "CASH", "Cash"
        MPESA = "MPESA", "M-Pesa"
        SPLIT = "SPLIT", "Split Payment"

    class Status(models.TextChoices):
        COMPLETED = "COMPLETED", "Completed"
        VOIDED = "VOIDED", "Voided"

    sale_number = models.CharField(max_length=50, unique=True, db_index=True)
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    organization = models.ForeignKey(
        "organizations.Organization",
        null=True,
        blank=True,
        related_name="sales",
        on_delete=models.PROTECT,
        help_text="Denormalised from the cashier; the tenant boundary for this row.",
    )
    branch = models.ForeignKey(
        "branches.Branch",
        null=True,
        blank=True,
        related_name="sales",
        on_delete=models.PROTECT,
        help_text="Where the sale was rung up. Null only for pre-branch rows.",
    )
    # The register this sale was rung on, and the shift running it. Both are
    # nullable: clients that predate till support keep working, and a till with
    # no open session still sells — the session is simply not stamped. When a
    # session is stamped, cash flows through the drawer are recorded as
    # movements on it, which is what makes shift reconciliation add up.
    business_unit = models.ForeignKey(
        "organizations.BusinessUnit",
        null=True,
        blank=True,
        related_name="sales",
        on_delete=models.PROTECT,
        help_text="The department that owns this sale; null for legacy/unattributed sales.",
    )
    till = models.ForeignKey(
        "branches.Till",
        null=True,
        blank=True,
        related_name="sales",
        on_delete=models.PROTECT,
        help_text="The register the sale was rung on, if the client named one.",
    )
    cash_session = models.ForeignKey(
        "branches.CashSession",
        null=True,
        blank=True,
        related_name="sales",
        on_delete=models.PROTECT,
        help_text="The open session at the till when the sale was created, if any.",
    )
    client_reference = models.CharField(
        max_length=64,
        blank=True,
        default="",
        db_index=True,
        help_text="POS idempotency key: repeating it returns the first sale.",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # Tender is separate from the net cash posted to the payment ledger.
    cash_received = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # Preserve the store's printed details and terms when settings change.
    receipt_details = models.JSONField(default=dict, blank=True)
    payment_method = models.CharField(max_length=10, choices=PaymentMethod.choices)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.COMPLETED,
        db_index=True,
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="sales_voided",
        on_delete=models.PROTECT,
    )
    void_reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            # Postgres treats empty strings as ordinary values, so the partial
            # condition keeps legacy rows (no reference) from colliding.
            models.UniqueConstraint(
                fields=["organization", "client_reference"],
                condition=~models.Q(client_reference=""),
                name="uniq_sale_org_client_ref",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "created_at"], name="idx_sale_org_created"),
            models.Index(fields=["branch", "created_at"], name="idx_sale_branch_created"),
        ]

    def __str__(self):
        return self.sale_number


class SaleItem(models.Model):
    """One line of a sale, with the money resolved at sale time.

    Every monetary column is written by the server from the product and its tax
    configuration — see ``compute_line_money`` in serializers.py. They are
    captured per line, not read from the product later, so a price or tax
    change never rewrites history.
    """

    sale = models.ForeignKey(Sale, related_name="items", on_delete=models.CASCADE)
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_abbreviation = models.CharField(max_length=16, blank=True, default="")
    unit_allows_fraction = models.BooleanField(default=False)
    # The listed unit price at sale time, resolved from the product.
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    # Landed cost at sale time. Historical margin needs this once the product's
    # cost changes. Null only for rows written before phase 5.
    unit_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    # Net (pre-tax) line amount. For an inclusive tax this is less than
    # ``unit_price * quantity``; the customer pays ``subtotal + tax_amount``.
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # A snapshot of the tax band applied, so a receipt can group tax per rate
    # without joining back through the product (whose rate may since have
    # changed) and so the eTIMS adapter has what it needs.
    tax_rate_name = models.CharField(max_length=64, blank=True, default="")
    tax_rate_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    # A cooked dish already consumed its ingredients before billing.
    prepared_meal = models.BooleanField(default=False)
    quantity_returned = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    # Cumulative quantity posted through completed returns.

    def __str__(self):
        return f"{self.quantity} x {self.product_id}"

    @property
    def quantity_returnable(self):
        remaining = self.quantity - self.quantity_returned
        return remaining if remaining > 0 else 0


class SaleReturn(models.Model):
    """A retail return against one completed sale.

    Lifecycle:

        REQUESTED -> AUTHORIZED -> COMPLETED
        REQUESTED -> REJECTED
        REQUESTED / AUTHORIZED -> CANCELLED

    Inventory and refunds move only on COMPLETED, once, under a row lock.
    """

    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "Requested"
        AUTHORIZED = "AUTHORIZED", "Authorized"
        COMPLETED = "COMPLETED", "Completed"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    class Reason(models.TextChoices):
        DAMAGED = "DAMAGED", "Damaged"
        WRONG_ITEM = "WRONG_ITEM", "Wrong item"
        CUSTOMER_CHANGE = "CUSTOMER_CHANGE", "Customer changed mind"
        EXPIRED = "EXPIRED", "Expired"
        OTHER = "OTHER", "Other"

    class RefundMethod(models.TextChoices):
        CASH = "CASH", "Cash"
        MPESA = "MPESA", "M-Pesa"
        STORE_CREDIT = "STORE_CREDIT", "Store credit"

    ALLOWED_TRANSITIONS = {
        Status.REQUESTED: {Status.AUTHORIZED, Status.REJECTED, Status.CANCELLED},
        Status.AUTHORIZED: {Status.COMPLETED, Status.CANCELLED},
        Status.COMPLETED: set(),
        Status.REJECTED: set(),
        Status.CANCELLED: set(),
    }

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="sale_returns",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    branch = models.ForeignKey(
        "branches.Branch",
        related_name="sale_returns",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    sale = models.ForeignKey(Sale, related_name="returns", on_delete=models.PROTECT)
    customer = models.ForeignKey(
        "customers.Customer",
        null=True,
        blank=True,
        related_name="returns",
        on_delete=models.SET_NULL,
    )
    number = models.CharField(max_length=50, unique=True, db_index=True)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.REQUESTED,
        db_index=True,
    )
    reason = models.CharField(max_length=20, choices=Reason.choices)
    notes = models.TextField(blank=True, default="")
    refund_method = models.CharField(
        max_length=16,
        choices=RefundMethod.choices,
        default=RefundMethod.CASH,
    )
    refund_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="returns_requested",
        on_delete=models.PROTECT,
    )
    authorized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="returns_authorized",
        on_delete=models.PROTECT,
    )
    authorized_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="returns_completed",
        on_delete=models.PROTECT,
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["organization", "created_at"], name="idx_return_org_created"),
            models.Index(fields=["sale", "status"], name="idx_return_sale_status"),
        ]

    def __str__(self):
        return self.number

    def can_transition_to(self, new_status) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS[self.status]


class SaleReturnLine(models.Model):
    sale_return = models.ForeignKey(SaleReturn, related_name="lines", on_delete=models.CASCADE)
    sale_item = models.ForeignKey(SaleItem, related_name="return_lines", on_delete=models.PROTECT)
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT)
    original_quantity = models.DecimalField(max_digits=12, decimal_places=3)
    already_returned = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    line_amount = models.DecimalField(max_digits=10, decimal_places=2)
    restock = models.BooleanField(
        default=True,
        help_text="False sends the units to damaged rather than sellable stock.",
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["sale_return", "sale_item"],
                name="uniq_return_line_sale_item",
            ),
        ]

    def __str__(self):
        return f"{self.sale_return_id}: {self.product_id} x {self.quantity}"


class RestaurantTable(BaseModel):
    """A named physical table at a restaurant department."""

    business_unit = models.ForeignKey(
        "organizations.BusinessUnit", related_name="restaurant_tables", on_delete=models.PROTECT
    )
    name = models.CharField(max_length=40)
    # Unknown for migrated legacy references until a manager supplies capacity.
    capacity = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(
                Lower("name"), "business_unit", name="uniq_restaurant_table_name"
            ),
            models.CheckConstraint(
                condition=models.Q(capacity__isnull=True) | models.Q(capacity__gt=0),
                name="chk_rest_table_capacity",
            ),
        ]

    def __str__(self):
        return self.name


class RestaurantMenuEntry(BaseModel):
    """Explicit department membership, without duplicating catalogue prices or stock."""

    business_unit = models.ForeignKey(
        "organizations.BusinessUnit", related_name="restaurant_menu", on_delete=models.PROTECT
    )
    product = models.ForeignKey(
        "catalog.Product", related_name="restaurant_menu_entries", on_delete=models.PROTECT
    )
    section = models.CharField(max_length=64, default="Menu")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["section", "product__name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["business_unit", "product"], name="uniq_restaurant_menu_product"
            )
        ]

    def __str__(self):
        return f"{self.business_unit_id}: {self.product_id}"


class RestaurantRecipeIngredient(BaseModel):
    """Quantity of an inventory product needed for one serving of a menu item."""

    menu_entry = models.ForeignKey(
        RestaurantMenuEntry, related_name="ingredients", on_delete=models.CASCADE
    )
    ingredient = models.ForeignKey(
        "catalog.Product", related_name="restaurant_recipe_uses", on_delete=models.PROTECT
    )
    # Persist the stock unit used to define the recipe; changing the product's
    # unit requires reconfiguring the recipe rather than silently converting it.
    unit = models.ForeignKey("catalog.Unit", on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)

    class Meta:
        ordering = ["ingredient__name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["menu_entry", "ingredient"], name="uniq_rest_recipe_ingredient"
            ),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="chk_recipe_qty"),
        ]

    def __str__(self):
        return f"{self.menu_entry_id}: {self.ingredient_id} x {self.quantity}"


class RestaurantOrder(BaseModel):
    """A waiter-entered restaurant order before payment is taken.

    Orders use the shared product catalogue but are operationally attributed to
    a restaurant business unit. Recipe ingredients are committed when sent to
    the kitchen; ordinary stocked products still move when checkout creates
    a sale (M-Pesa reserves those products until settlement).
    """

    class OrderType(models.TextChoices):
        DINE_IN = "DINE_IN", "Dine in"
        TAKEAWAY = "TAKEAWAY", "Takeaway"
        DELIVERY = "DELIVERY", "Delivery"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        SENT = "SENT", "Sent to kitchen"
        READY = "READY", "Ready"
        SERVED = "SERVED", "Served"
        CANCELLED = "CANCELLED", "Cancelled"

    ALLOWED_TRANSITIONS = {
        Status.OPEN: {Status.SENT, Status.CANCELLED},
        Status.SENT: {Status.READY, Status.CANCELLED},
        Status.READY: {Status.SERVED, Status.CANCELLED},
        Status.SERVED: set(),
        Status.CANCELLED: set(),
    }

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="restaurant_orders",
        on_delete=models.PROTECT,
    )
    branch = models.ForeignKey(
        "branches.Branch",
        related_name="restaurant_orders",
        on_delete=models.PROTECT,
    )
    business_unit = models.ForeignKey(
        "organizations.BusinessUnit",
        related_name="restaurant_orders",
        on_delete=models.PROTECT,
    )
    table = models.ForeignKey(
        RestaurantTable, related_name="orders", on_delete=models.PROTECT, null=True, blank=True
    )
    sale = models.OneToOneField(
        Sale,
        related_name="restaurant_order",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    order_number = models.CharField(max_length=40)
    client_reference = models.CharField(max_length=64, blank=True, default="")
    order_type = models.CharField(max_length=12, choices=OrderType.choices)
    table_reference = models.CharField(max_length=40, blank=True, default="")
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.OPEN, db_index=True
    )
    # Changes only when lines are appended. A stale ready/serve/bill request
    # cannot acknowledge a later round it has not seen.
    revision = models.PositiveIntegerField(default=0)
    subtotal_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="restaurant_orders_created",
        on_delete=models.PROTECT,
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    served_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "order_number"],
                name="uniq_rest_order_org_number",
            ),
            models.UniqueConstraint(
                fields=["organization", "client_reference"],
                condition=~models.Q(client_reference=""),
                name="uniq_rest_order_org_client_ref",
            ),
        ]
        indexes = [
            models.Index(
                fields=["branch", "status", "created_at"],
                name="idx_rest_order_branch_status",
            ),
            models.Index(
                fields=["business_unit", "created_at"],
                name="idx_rest_order_unit_created",
            ),
        ]

    def can_transition_to(self, new_status):
        return new_status in self.ALLOWED_TRANSITIONS[self.status]

    def __str__(self):
        return self.order_number


class RestaurantOrderAddition(BaseModel):
    """One idempotent request to append lines to an existing order."""

    order = models.ForeignKey(RestaurantOrder, related_name="additions", on_delete=models.CASCADE)
    client_reference = models.CharField(max_length=64)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order", "client_reference"], name="uniq_rest_order_add_ref"
            )
        ]


class RestaurantOrderItem(models.Model):
    """A priced snapshot of one shared catalogue product on an order."""

    order = models.ForeignKey(RestaurantOrder, related_name="items", on_delete=models.CASCADE)
    addition = models.ForeignKey(
        RestaurantOrderAddition,
        related_name="items",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    preparation_status = models.CharField(
        max_length=12, choices=RestaurantOrder.Status.choices, default=RestaurantOrder.Status.OPEN
    )
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    notes = models.CharField(max_length=255, blank=True, default="")
    # Server-only snapshot at kitchen dispatch. Existing and non-recipe
    # orders have an empty list. Each quantity is per serving, in stock units.
    recipe_snapshot = models.JSONField(default=list, blank=True)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_rate_name = models.CharField(max_length=64, blank=True, default="")
    tax_rate_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # Per-line kitchen/service timestamps. The order keeps its own round-level
    # timestamps; these record when this exact line was prepared, served or
    # cancelled so partial acknowledgement is auditable and measurable.
    ready_at = models.DateTimeField(null=True, blank=True)
    served_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="chk_rest_order_item_qty_positive",
            ),
        ]

    def __str__(self):
        return f"{self.order.order_number}: {self.product_id} x {self.quantity}"


class RestaurantBill(BaseModel):
    """One guest's share of a restaurant order, split by items or amount.

    A bill is a priced snapshot carved out of the order's lines. It can be
    settled independently — creating its own sale, receipt and payment ledger
    — while the order and its table remain open until every bill is paid.
    """

    order = models.ForeignKey(RestaurantOrder, related_name="bills", on_delete=models.CASCADE)
    position = models.PositiveSmallIntegerField()
    customer_name = models.CharField(max_length=80, blank=True, default="")
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    sale = models.OneToOneField(
        Sale,
        related_name="restaurant_bill",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="restaurant_bills_created",
        on_delete=models.PROTECT,
    )

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "position"], name="uniq_restaurant_bill_position"
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="chk_restaurant_bill_amount"
            ),
        ]

    def __str__(self):
        return f"{self.order_id} bill {self.position}"


class RestaurantBillItem(models.Model):
    """Quantity and money allocated from one order line to one split bill."""

    bill = models.ForeignKey(RestaurantBill, related_name="lines", on_delete=models.CASCADE)
    order_item = models.ForeignKey(
        RestaurantOrderItem, related_name="bill_allocations", on_delete=models.PROTECT
    )
    quantity = models.PositiveIntegerField()
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["bill", "order_item"], name="uniq_restaurant_bill_line"
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0), name="chk_restaurant_bill_line_qty"
            ),
        ]

    def __str__(self):
        return f"{self.bill_id}: {self.order_item_id} x {self.quantity}"


class HeldBasket(BaseModel):
    """An unpaid basket. Recalling archives the snapshot without deleting it."""

    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    branch = models.ForeignKey("branches.Branch", on_delete=models.PROTECT)
    business_unit = models.ForeignKey(
        "organizations.BusinessUnit", null=True, on_delete=models.PROTECT
    )
    lines = models.JSONField()
    recalled_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(fields=["cashier", "branch", "business_unit"], name="held_staff_branch")
        ]

    def __str__(self):
        return f"Held basket {self.pk}"
