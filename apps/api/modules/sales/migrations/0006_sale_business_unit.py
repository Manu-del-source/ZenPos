import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("organizations", "0004_business_units"),
        ("sales", "0005_sale_cash_session_sale_till"),
    ]

    operations = [
        migrations.AddField(
            model_name="sale",
            name="business_unit",
            field=models.ForeignKey(
                blank=True,
                help_text="The department that owns this sale; null for legacy/unattributed sales.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="sales",
                to="organizations.businessunit",
            ),
        ),
    ]
