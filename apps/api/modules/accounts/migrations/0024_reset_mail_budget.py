from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0023_cashier_scan_access")]

    operations = [
        migrations.CreateModel(
            name="ResetMailBudget",
            fields=[
                ("recipient", models.CharField(max_length=64, primary_key=True, serialize=False)),
                ("day", models.DateField()),
                ("sent", models.PositiveSmallIntegerField(default=0)),
            ],
        ),
    ]
