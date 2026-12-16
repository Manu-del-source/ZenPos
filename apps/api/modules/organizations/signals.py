"""Provision the default departments whenever a tenant branch is created."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import BusinessUnit, Organization


@receiver(post_save, sender="branches.Branch")
def create_default_business_units(sender, instance, created, **kwargs):
    if not created:
        return

    organization = instance.organization
    if organization.business_type == Organization.BusinessType.RESTAURANT:
        definitions = [("Restaurant", "restaurant", BusinessUnit.UnitType.RESTAURANT)]
    elif organization.business_type == Organization.BusinessType.HYBRID:
        definitions = [
            ("Supermarket", "supermarket", BusinessUnit.UnitType.RETAIL),
            ("Restaurant", "restaurant", BusinessUnit.UnitType.RESTAURANT),
        ]
    else:
        definitions = [("Retail", "retail", BusinessUnit.UnitType.RETAIL)]

    for name, code, unit_type in definitions:
        BusinessUnit.objects.get_or_create(
            branch=instance,
            code=code,
            defaults={
                "organization": organization,
                "name": name,
                "unit_type": unit_type,
            },
        )
