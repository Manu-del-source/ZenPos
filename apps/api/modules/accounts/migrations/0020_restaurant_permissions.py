"""Separate restaurant operations from retail checkout and financial access."""

from django.db import migrations

PERMISSIONS = {
    "restaurant.orders.view": "View restaurant orders and their totals",
    "restaurant.orders.create": "Create restaurant orders and send them to the kitchen",
    "restaurant.orders.serve": "Mark prepared restaurant orders as served",
    "restaurant.orders.cancel": "Cancel restaurant orders",
    "restaurant.kitchen.view": "View preparation tickets without financial totals",
    "restaurant.kitchen.ready": "Mark kitchen tickets as ready",
}


def seed_restaurant_permissions(apps, schema_editor):
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")

    for code, description in PERMISSIONS.items():
        Permission.objects.update_or_create(
            code=code, defaults={"module": "restaurant", "description": description}
        )

    for name, description in (
        ("WAITER", "Take, send and serve restaurant orders"),
        ("KITCHEN_STAFF", "View and prepare kitchen tickets"),
    ):
        Role.objects.update_or_create(
            organization=None,
            name=name,
            defaults={"description": description, "is_system": True},
        )

    grants = {
        "SUPER_ADMIN": set(PERMISSIONS),
        "ADMIN": set(PERMISSIONS),
        "MANAGER": set(PERMISSIONS),
        "SUPERVISOR": set(PERMISSIONS),
        "CASHIER": {"restaurant.orders.view"},
        "WAITER": {
            "branches.view", "restaurant.orders.view", "restaurant.orders.create",
            "restaurant.orders.serve",
        },
        "KITCHEN_STAFF": {
            "branches.view", "restaurant.kitchen.view", "restaurant.kitchen.ready",
        },
    }
    for role in Role.objects.filter(organization__isnull=True, name__in=grants):
        for permission in Permission.objects.filter(code__in=grants[role.name]):
            RolePermission.objects.get_or_create(role=role, permission=permission)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0019_restore_system_rbac")]

    # Do not delete staff role assignments on a code rollback.
    operations = [
        migrations.RunPython(seed_restaurant_permissions, migrations.RunPython.noop)
    ]
