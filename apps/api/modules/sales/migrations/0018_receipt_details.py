from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0005_receipt_settings"),
        ("sales", "0017_restaurant_order_delivery"),
    ]

    operations = [
        migrations.AddField(
            model_name="sale",
            name="cash_received",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
        migrations.AddField(
            model_name="sale",
            name="receipt_details",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
