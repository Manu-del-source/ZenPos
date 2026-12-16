from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("customers", "0003_customer_deleted_at_ledger_balance")]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="privacy_redacted_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddConstraint(
            model_name="customer",
            constraint=models.CheckConstraint(
                condition=models.Q(privacy_redacted_at__isnull=True)
                | models.Q(deleted_at__isnull=False, name="Redacted customer", phone=""),
                name="customer_privacy_redacted_archived",
            ),
        ),
    ]
