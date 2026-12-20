from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("branches", "0004_zreport")]

    operations = [
        migrations.AlterField(
            model_name="cashmovement",
            name="source",
            field=models.CharField(
                choices=[
                    ("MANUAL", "Manual movement"),
                    ("SALE", "Cash sale"),
                    ("REFUND", "Cash refund"),
                    ("CARD", "Card declared at close"),
                ],
                default="MANUAL",
                max_length=10,
            ),
        ),
    ]
