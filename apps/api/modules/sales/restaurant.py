"""Shared restaurant setup and table occupancy rules."""

from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Exists, F, OuterRef, Q, Sum

from modules.organizations.models import BusinessUnit, Organization

from .models import RestaurantBill, RestaurantOrder, Sale
from .settlement import fully_paid_sales

CENT = Decimal("0.01")

# The progression of one line, and of the order as the least advanced line.
STATUS_RANK = {
    RestaurantOrder.Status.OPEN: 0,
    RestaurantOrder.Status.SENT: 1,
    RestaurantOrder.Status.READY: 2,
    RestaurantOrder.Status.SERVED: 3,
}


def restaurant_departments(queryset):
    return queryset.filter(
        is_active=True,
        branch__is_active=True,
        branch__organization_id=F("organization_id"),
        organization__business_type__in=(
            Organization.BusinessType.RESTAURANT,
            Organization.BusinessType.HYBRID,
        ),
        unit_type__in=(BusinessUnit.UnitType.RESTAURANT, BusinessUnit.UnitType.CAFE),
    )


def occupied_orders(queryset):
    """An order keeps its table until cancelled, fully paid, or deliberately voided.

    A split order has no single linked sale; it is settled only once every
    split bill carries a fully paid sale. An unpaid, unbilled or voided bill
    keeps the table occupied.
    """
    paid = fully_paid_sales(Sale.objects.all()).values("pk")
    bill_paid = RestaurantBill.objects.filter(order_id=OuterRef("pk"), sale_id__in=paid)
    bill_unpaid = RestaurantBill.objects.filter(order_id=OuterRef("pk")).filter(
        Q(sale__isnull=True) | ~Q(sale_id__in=paid)
    )
    return (
        queryset.exclude(status=RestaurantOrder.Status.CANCELLED)
        .exclude(sale_id__in=paid)
        .exclude(sale__status=Sale.Status.VOIDED)
        # A split order whose every bill carries a settled sale has released
        # its table; a split order with any unbilled or unpaid bill still holds
        # it, and a plain order (no bills) is judged by its own sale above.
        .exclude(Q(Exists(bill_paid)) & ~Q(Exists(bill_unpaid)))
    )


def active_order_items(order):
    """Lines that still appear on the bill; cancelled lines are history only."""
    return order.items.exclude(preparation_status=RestaurantOrder.Status.CANCELLED)


def order_item_totals(order):
    """(subtotal, tax, total) for the active lines; zero when none remain."""
    totals = active_order_items(order).aggregate(
        subtotal=Sum("subtotal"), tax=Sum("tax_amount")
    )
    subtotal = totals["subtotal"] or 0
    tax = totals["tax"] or 0
    if not hasattr(subtotal, "quantize"):
        from decimal import Decimal

        subtotal = Decimal(str(subtotal)).quantize(Decimal("0.01"))
        tax = Decimal(str(tax)).quantize(Decimal("0.01"))
    return subtotal, tax, subtotal + tax


def derived_order_status(order):
    """The least advanced active line decides the order state.

    A served drink does not make the whole tab served while a main course is
    still with the kitchen, and an empty tab (every line cancelled) is
    cancelled.
    """
    states = set(active_order_items(order).values_list("preparation_status", flat=True))
    if not states:
        return RestaurantOrder.Status.CANCELLED
    return min(states, key=lambda state: STATUS_RANK.get(state, 0))


def table_is_occupied(table, *, exclude_order_id=None):
    """Whether any other live order currently holds this table."""
    orders = table.orders.all()
    if exclude_order_id is not None:
        orders = orders.exclude(pk=exclude_order_id)
    return occupied_orders(orders).exists()


def allocate_total(amount, weights):
    """Split ``amount`` (a Decimal with cents) across integer ``weights``.

    Every returned share is a whole cent and the shares sum back to
    ``amount`` exactly; leftover cents go to the earliest weights (largest
    remainder, ties broken by position). Returns an empty list for no weights.
    """
    if not weights:
        return []
    amount = Decimal(amount).quantize(CENT, rounding=ROUND_HALF_UP)
    total_weight = sum(weights)
    if total_weight <= 0:
        raise ValueError("weights must sum to a positive number")
    if amount < 0:
        raise ValueError("amount must not be negative")
    cents = int((amount / CENT).to_integral_value(rounding=ROUND_HALF_UP))
    exact = [Decimal(cents) * Decimal(weight) / Decimal(total_weight) for weight in weights]
    floors = [int(value) for value in exact]
    remainder = cents - sum(floors)
    order = sorted(
        range(len(weights)), key=lambda i: (-(exact[i] - floors[i]), i)
    )
    for index in order[:remainder]:
        floors[index] += 1
    return [Decimal(value) * CENT for value in floors]


def allocate_evenly(amount, ways):
    """Split an amount into ``ways`` equal shares whose cents sum exactly."""
    return allocate_total(amount, [1] * ways)
