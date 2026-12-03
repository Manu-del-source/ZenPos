import django.db.models.deletion
import uuid

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0006_sale_business_unit"),
    ]

    operations = [
        migrations.CreateModel(
            name="RestaurantOrder",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("order_number", models.CharField(max_length=40)),
                ("order_type", models.CharField(choices=[("DINE_IN", "Dine in"), ("TAKEAWAY", "Takeaway")], max_length=12)),
                ("table_reference", models.CharField(blank=True, default="", max_length=40)),
                ("status", models.CharField(choices=[("OPEN", "Open"), ("SENT", "Sent to kitchen"), ("READY", "Ready"), ("SERVED", "Served"), ("CANCELLED", "Cancelled")], db_index=True, default="OPEN", max_length=12)),
                ("subtotal_amount", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("tax_amount", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("total_amount", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("ready_at", models.DateTimeField(blank=True, null=True)),
                ("served_at", models.DateTimeField(blank=True, null=True)),
                ("cancelled_at", models.DateTimeField(blank=True, null=True)),
                ("cancel_reason", models.CharField(blank=True, default="", max_length=255)),
                ("branch", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_orders", to="branches.branch")),
                ("business_unit", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_orders", to="organizations.businessunit")),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_orders_created", to="accounts.user")),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_orders", to="organizations.organization")),
            ],
            options={"ordering": ["-created_at", "-id"]},
        ),
        migrations.AddConstraint(
            model_name="restaurantorder",
            constraint=models.UniqueConstraint(fields=("organization", "order_number"), name="uniq_rest_order_org_number"),
        ),
        migrations.AddField(
            model_name="restaurantorder",
            name="client_reference",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddConstraint(
            model_name="restaurantorder",
            constraint=models.UniqueConstraint(
                condition=~models.Q(("client_reference", "")),
                fields=("organization", "client_reference"),
                name="uniq_rest_order_org_client_ref",
            ),
        ),
        migrations.AddIndex(
            model_name="restaurantorder",
            index=models.Index(fields=["branch", "status", "created_at"], name="idx_rest_order_branch_status"),
        ),
        migrations.AddIndex(
            model_name="restaurantorder",
            index=models.Index(fields=["business_unit", "created_at"], name="idx_rest_order_unit_created"),
        ),
        migrations.CreateModel(
            name="RestaurantOrderItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.PositiveIntegerField()),
                ("notes", models.CharField(blank=True, default="", max_length=255)),
                ("unit_price", models.DecimalField(decimal_places=2, max_digits=14)),
                ("subtotal", models.DecimalField(decimal_places=2, max_digits=14)),
                ("tax_amount", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("tax_rate_name", models.CharField(blank=True, default="", max_length=64)),
                ("tax_rate_percent", models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True)),
                ("order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="items", to="sales.restaurantorder")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="catalog.product")),
            ],
            options={"ordering": ["id"]},
        ),
        migrations.AddConstraint(
            model_name="restaurantorderitem",
            constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="chk_rest_order_item_qty_positive"),
        ),
    ]
