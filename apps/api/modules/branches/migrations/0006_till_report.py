from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("branches", "0005_card_closeout")]

    operations = [
        migrations.AddField(
            model_name="till",
            name="fixed_float",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
        migrations.AddField(
            model_name="cashsession",
            name="till_report",
            field=models.JSONField(editable=False, null=True),
        ),
    ]
