import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0003_incoming_till_transactions"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="merchanttillaccount",
            name="manual_confirmation_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="payment",
            name="manual_mpesa_account",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="manual_payments", to="payments.merchanttillaccount",
            ),
        ),
        migrations.AddField(
            model_name="payment",
            name="manual_reconciled_by",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="reconciled_manual_payments", to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="payment",
            name="manual_reconciled_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("provider_reference"),
                condition=models.Q(manual_mpesa_account__isnull=False),
                name="uniq_manual_mpesa_reference",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=models.Q(manual_mpesa_account__isnull=True) | (
                    models.Q(method="MPESA", received_by__isnull=False)
                    & ~models.Q(provider_reference="")
                    & models.Q(status__in=["COMPLETED", "REFUNDED"])
                ),
                name="manual_mpesa_is_confirmed_payment",
            ),
        ),
        migrations.CreateModel(
            name="MpesaReceiptLock",
            fields=[
                ("reference", models.CharField(max_length=64, primary_key=True, serialize=False)),
            ],
        ),
    ]
