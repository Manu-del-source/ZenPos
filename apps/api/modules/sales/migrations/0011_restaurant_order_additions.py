import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def initialize_preparation_status(apps, schema_editor):
    Item = apps.get_model("sales", "RestaurantOrderItem")
    db = schema_editor.connection.alias
    for status in ("SENT", "READY", "SERVED", "CANCELLED"):
        Item.objects.using(db).filter(order__status=status).update(preparation_status=status)


class Migration(migrations.Migration):
    dependencies = [("sales", "0010_restaurant_recipes")]

    operations = [
        migrations.AddField(
            model_name="restaurantorder",
            name="revision",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.CreateModel(
            name="RestaurantOrderAddition",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("client_reference", models.CharField(max_length=64)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ("order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="additions", to="sales.restaurantorder")),
            ],
        ),
        migrations.AddConstraint(
            model_name="restaurantorderaddition",
            constraint=models.UniqueConstraint(fields=("order", "client_reference"), name="uniq_rest_order_add_ref"),
        ),
        migrations.AddField(
            model_name="restaurantorderitem",
            name="addition",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="items", to="sales.restaurantorderaddition"),
        ),
        migrations.AddField(
            model_name="restaurantorderitem",
            name="preparation_status",
            field=models.CharField(
                choices=[
                    ("OPEN", "Open"),
                    ("SENT", "Sent to kitchen"),
                    ("READY", "Ready"),
                    ("SERVED", "Served"),
                    ("CANCELLED", "Cancelled"),
                ],
                default="OPEN",
                max_length=12,
            ),
        ),
        migrations.RunPython(initialize_preparation_status, migrations.RunPython.noop),
    ]
