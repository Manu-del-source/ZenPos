import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0005_restaurant_use")]

    operations = [
        migrations.CreateModel(
            name="KitchenStock",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        primary_key=True, default=uuid.uuid4, editable=False, serialize=False
                    ),
                ),
                (
                    "stock",
                    models.ForeignKey(
                        "inventory.branchstock", on_delete=models.PROTECT, related_name="kitchens"
                    ),
                ),
                (
                    "department",
                    models.ForeignKey("organizations.businessunit", on_delete=models.PROTECT),
                ),
                ("quantity", models.DecimalField(max_digits=12, decimal_places=3)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=["stock", "department"], name="unique_kitchen_stock"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(quantity__gte=0), name="kitchen_nonnegative"
                    ),
                ]
            },
        ),
    ]
