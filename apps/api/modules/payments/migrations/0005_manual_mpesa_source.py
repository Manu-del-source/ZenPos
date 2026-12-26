import django.db.models.functions.text
from django.db import migrations, models


def mark_existing_manual_payments(apps, schema_editor):
    payment = apps.get_model("payments", "Payment")
    payments = payment.objects.using(schema_editor.connection.alias)
    payments.filter(manual_mpesa_account__isnull=False).update(source="MANUAL")
    # Old STK attempts and matched Till receipts remain provider-originated.
    payments.filter(method="MPESA", source="", manual_mpesa_account__isnull=True).filter(
        models.Q(attempts__isnull=False) | models.Q(matched_till_transaction__isnull=False),
    ).distinct().update(source="API")


def detach_reference_free_accounts(apps, schema_editor):
    # The previous schema could not represent an optional reference on an
    # attributed manual payment. Keep the payment on rollback, without that
    # optional attribution.
    payment = apps.get_model("payments", "Payment")
    payment.objects.using(schema_editor.connection.alias).filter(
        source="MANUAL", provider_reference="", manual_mpesa_account__isnull=False,
    ).update(manual_mpesa_account=None)


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0004_manual_mpesa_confirmation"),
    ]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="source",
            field=models.CharField(
                blank=True, choices=[("MANUAL", "Manually confirmed"), ("API", "API verified")],
                default="", max_length=10,
            ),
        ),
        migrations.RemoveConstraint(
            model_name="payment", name="uniq_manual_mpesa_reference",
        ),
        migrations.RemoveConstraint(
            model_name="payment", name="manual_mpesa_is_confirmed_payment",
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("provider_reference"),
                condition=(
                    models.Q(source="MANUAL") | models.Q(manual_mpesa_account__isnull=False)
                ) & ~models.Q(provider_reference=""),
                name="uniq_manual_mpesa_reference",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.UniqueConstraint(
                fields=["sale"],
                condition=models.Q(source="MANUAL", status="COMPLETED"),
                name="uniq_manual_mpesa_sale",
            ),
        ),
        migrations.AddConstraint(
            model_name="payment",
            constraint=models.CheckConstraint(
                condition=(
                    ~models.Q(source="MANUAL") & models.Q(manual_mpesa_account__isnull=True)
                ) | (
                    ~models.Q(source="API") & models.Q(method="MPESA", received_by__isnull=False)
                    & models.Q(status__in=["COMPLETED", "REFUNDED"])
                ),
                name="manual_mpesa_is_confirmed_payment",
            ),
        ),
        migrations.RunPython(mark_existing_manual_payments, detach_reference_free_accounts),
    ]
