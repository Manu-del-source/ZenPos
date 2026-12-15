import uuid

import django.db.models.deletion
from django.db import migrations, models
from django.db.models.functions import Lower


def migrate_table_references(apps, schema_editor):
    Order = apps.get_model("sales", "RestaurantOrder")
    Table = apps.get_model("sales", "RestaurantTable")
    db = schema_editor.connection.alias
    orders = Order.objects.using(db).filter(order_type="DINE_IN").exclude(table_reference="")
    for order in orders.order_by("created_at", "id").iterator(chunk_size=500):
        name = order.table_reference.strip()
        if not name:
            continue
        table = Table.objects.using(db).filter(
            business_unit_id=order.business_unit_id, name__iexact=name
        ).first()
        if table is None:
            table = Table.objects.using(db).create(
                business_unit_id=order.business_unit_id, name=name
            )
        Order.objects.using(db).filter(pk=order.pk).update(table_id=table.pk)


class Migration(migrations.Migration):
    dependencies = [("sales", "0008_restaurant_order_sale")]

    operations = [
        migrations.CreateModel(
            name="RestaurantTable",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=40)),
                ("capacity", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("is_active", models.BooleanField(default=True)),
                ("business_unit", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_tables", to="organizations.businessunit")),
            ],
            options={"ordering": ["name", "id"]},
        ),
        migrations.AddConstraint(
            model_name="restauranttable",
            constraint=models.UniqueConstraint(Lower("name"), "business_unit", name="uniq_restaurant_table_name"),
        ),
        migrations.AddConstraint(
            model_name="restauranttable",
            constraint=models.CheckConstraint(condition=models.Q(capacity__isnull=True) | models.Q(capacity__gt=0), name="chk_rest_table_capacity"),
        ),
        migrations.CreateModel(
            name="RestaurantMenuEntry",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("section", models.CharField(default="Menu", max_length=64)),
                ("is_active", models.BooleanField(default=True)),
                ("business_unit", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_menu", to="organizations.businessunit")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_menu_entries", to="catalog.product")),
            ],
            options={"ordering": ["section", "product__name", "id"]},
        ),
        migrations.AddConstraint(
            model_name="restaurantmenuentry",
            constraint=models.UniqueConstraint(fields=("business_unit", "product"), name="uniq_restaurant_menu_product"),
        ),
        migrations.AddField(
            model_name="restaurantorder",
            name="table",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="orders", to="sales.restauranttable"),
        ),
        migrations.RunPython(migrate_table_references, migrations.RunPython.noop),
    ]
