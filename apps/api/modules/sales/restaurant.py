"""Shared restaurant setup and table occupancy rules."""

from django.db.models import F

from modules.organizations.models import BusinessUnit, Organization

from .models import RestaurantOrder, Sale
from .settlement import fully_paid_sales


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
