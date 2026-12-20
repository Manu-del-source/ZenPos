from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0021_restaurant_setup_permission"),
        ("branches", "0004_zreport"),
        ("organizations", "0004_business_units"),
    ]
    operations = [
        migrations.AddField(
            model_name="employee",
            name=name,
            field=models.ForeignKey(
                to=target, null=True, blank=True, on_delete=models.PROTECT,
                related_name="assigned_cashiers",
            ),
        )
        for name, target in (
            ("assigned_unit", "organizations.businessunit"),
            ("assigned_till", "branches.till"),
        )
    ]
