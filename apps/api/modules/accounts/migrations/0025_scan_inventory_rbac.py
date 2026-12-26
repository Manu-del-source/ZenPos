"""Add the least-privilege Storekeeper role for scan inventory."""

from django.db import migrations

STOREKEEPER_PERMISSIONS = (
    "branches.view",
    "products.view",
    "products.scan",
    "products.create",
    "inventory.view",
    "inventory.adjust",
    "purchases.view",
    "purchases.create",
    "purchases.receive",
)


def seed_scan_inventory_rbac(apps, schema_editor):
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")

    storekeeper, _ = Role.objects.update_or_create(
        organization=None,
        name="STOREKEEPER",
        defaults={
            "description": (
                "Receives, registers and counts stock without sales or price administration"
            ),
            "is_system": True,
        },
    )
    for code in STOREKEEPER_PERMISSIONS:
        permission = Permission.objects.filter(code=code).first()
        if permission is not None:
            RolePermission.objects.get_or_create(role=storekeeper, permission=permission)


def remove_scan_inventory_rbac(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    UserRole = apps.get_model("accounts", "UserRole")
    role = Role.objects.filter(organization=None, name="STOREKEEPER").first()
    if role is not None and not UserRole.objects.filter(role=role).exists():
        role.delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0024_reset_mail_budget")]
    operations = [migrations.RunPython(seed_scan_inventory_rbac, remove_scan_inventory_rbac)]
