from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("organizations", "0004_business_units")]

    operations = [
        migrations.AddField(
            model_name="organization",
            name="receipt_pin",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.AddField(
            model_name="organization",
            name="receipt_footer",
            field=models.CharField(blank=True, default="", max_length=240),
        ),
    ]
