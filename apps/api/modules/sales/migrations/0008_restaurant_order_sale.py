from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("sales", "0007_restaurant_orders")]

    operations = [
        migrations.AddField(
            model_name="restaurantorder",
            name="sale",
            field=models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="restaurant_order", to="sales.sale",
            ),
        )
    ]
