"""Give the built-in cashier exact barcode access without back-office stock access."""

from django.db import migrations


def restrict_cashier(apps, schema_editor):
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    scan, _ = Permission.objects.get_or_create(
        code="products.scan",
        defaults={"module": "catalog", "description": "Look up an exact barcode at checkout"},
    )
    system_roles = Role.objects.filter(organization__isnull=True, is_system=True)
    # Catalogue readers already have exact lookup. Record it explicitly so
    # scoped delegation still allows an administrator to assign CASHIER.
    for role in system_roles.filter(permissions__code="products.view").exclude(name="CASHIER"):
        RolePermission.objects.get_or_create(role=role, permission=scan)
    for role in system_roles.filter(name="CASHIER"):
        RolePermission.objects.get_or_create(role=role, permission=scan)
        RolePermission.objects.filter(
            role=role, permission__code__in=["products.view", "inventory.view"]
        ).delete()


def restore_cashier(apps, schema_editor):
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    system_roles = Role.objects.filter(organization__isnull=True, is_system=True)
    for role in system_roles.filter(name="CASHIER"):
        for permission in Permission.objects.filter(code__in=["products.view", "inventory.view"]):
            RolePermission.objects.get_or_create(role=role, permission=permission)
    RolePermission.objects.filter(role__in=system_roles, permission__code="products.scan").delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0022_cashier_station")]
    operations = [migrations.RunPython(restrict_cashier, restore_cashier)]
