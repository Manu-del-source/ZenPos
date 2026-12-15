"""Shared restaurant setup and table occupancy rules."""

from django.db.models import F, Sum

from modules.organizations.models import BusinessUnit, Organization

from .models import RestaurantOrder, Sale
from .settlement import fully_paid_sales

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
    """An order keeps its table until cancelled, fully paid, or deliberately voided."""
    paid = fully_paid_sales(Sale.objects.all()).values("pk")
    return (
        queryset.exclude(status=RestaurantOrder.Status.CANCELLED)
        .exclude(sale_id__in=paid)
        .exclude(sale__status=Sale.Status.VOIDED)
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
