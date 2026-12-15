from django.db import migrations


def seed_restaurant_setup(apps, schema_editor):
    Permission = apps.get_model("accounts", "Permission")
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    permission, _ = Permission.objects.update_or_create(
        code="restaurant.setup.manage",
        defaults={"module": "restaurant", "description": "Manage restaurant tables and menu"},
    )
    for role in Role.objects.filter(
        organization__isnull=True, name__in=("SUPER_ADMIN", "ADMIN", "MANAGER")
    ):
        RolePermission.objects.get_or_create(role=role, permission=permission)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0020_restaurant_permissions")]
    operations = [migrations.RunPython(seed_restaurant_setup, migrations.RunPython.noop)]
