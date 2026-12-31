from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0005_manual_mpesa_source")]
    operations = [
        migrations.AlterField(
            model_name="payment",
            name="method",
            field=models.CharField(
                choices=[("CASH", "Cash"), ("MPESA", "M-Pesa"), ("CARD", "Card")],
                max_length=10,
            ),
        ),
    ]
