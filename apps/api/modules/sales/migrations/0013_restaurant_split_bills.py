import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("sales", "0012_restaurant_order_item_tracking"),
    ]

    operations = [
        migrations.CreateModel(
            name="RestaurantBill",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("position", models.PositiveSmallIntegerField()),
                ("customer_name", models.CharField(blank=True, default="", max_length=80)),
                ("subtotal", models.DecimalField(decimal_places=2, max_digits=14)),
                ("tax_amount", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=14)),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_bills_created", to=settings.AUTH_USER_MODEL)),
                ("order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="bills", to="sales.restaurantorder")),
                ("sale", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="restaurant_bill", to="sales.sale")),
            ],
            options={"ordering": ["position", "id"]},
        ),
        migrations.AddConstraint(
            model_name="restaurantbill",
            constraint=models.UniqueConstraint(fields=("order", "position"), name="uniq_restaurant_bill_position"),
        ),
        migrations.AddConstraint(
            model_name="restaurantbill",
            constraint=models.CheckConstraint(condition=models.Q(("amount__gt", 0)), name="chk_restaurant_bill_amount"),
        ),
        migrations.CreateModel(
            name="RestaurantBillItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("quantity", models.PositiveIntegerField()),
                ("subtotal", models.DecimalField(decimal_places=2, max_digits=14)),
                ("tax_amount", models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=14)),
                ("bill", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="sales.restaurantbill")),
                ("order_item", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="bill_allocations", to="sales.restaurantorderitem")),
            ],
            options={"ordering": ["id"]},
        ),
        migrations.AddConstraint(
            model_name="restaurantbillitem",
            constraint=models.UniqueConstraint(fields=("bill", "order_item"), name="uniq_restaurant_bill_line"),
        ),
        migrations.AddConstraint(
            model_name="restaurantbillitem",
            constraint=models.CheckConstraint(condition=models.Q(("quantity__gt", 0)), name="chk_restaurant_bill_line_qty"),
        ),
    ]
