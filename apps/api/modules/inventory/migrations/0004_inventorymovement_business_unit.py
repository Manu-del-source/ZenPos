import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0003_stockcount_stockcountline_and_more"),
        ("organizations", "0004_business_units"),
    ]

    operations = [
        migrations.AddField(
            model_name="inventorymovement",
            name="business_unit",
            field=models.ForeignKey(
                blank=True,
                help_text="Department responsible for the movement; stock remains shared at branch level.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="inventory_movements",
                to="organizations.businessunit",
            ),
        ),
    ]
