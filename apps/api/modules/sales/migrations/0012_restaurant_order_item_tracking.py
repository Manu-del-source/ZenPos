from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0011_restaurant_order_additions"),
    ]

    operations = [
        migrations.AddField(
            model_name="restaurantorderitem",
            name="cancel_reason",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="restaurantorderitem",
            name="cancelled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="restaurantorderitem",
            name="ready_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="restaurantorderitem",
            name="served_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
