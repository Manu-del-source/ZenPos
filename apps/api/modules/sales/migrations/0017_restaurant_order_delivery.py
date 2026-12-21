from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("sales", "0016_restaurant_split_integrity")]

    operations = [
        migrations.AlterField(
            model_name="restaurantorder",
            name="order_type",
            field=models.CharField(
                choices=[
                    ("DINE_IN", "Dine in"),
                    ("TAKEAWAY", "Takeaway"),
                    ("DELIVERY", "Delivery"),
                ],
                max_length=12,
            ),
        ),
    ]
