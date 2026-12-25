"""Branch context for stock adjustments, and replay-safe opening stock.

Two unique constraints do the load-bearing work here:

* ``uniq_opening_balance_reference`` stops a retried opening-stock request (or
  a retried product registration) from posting the same balance twice, even
  when two workers race each other;
* ``uniq_adjustment_idempotency_key`` does the same for ordinary adjustments
  sent with a client-supplied idempotency key.

Both are partial indexes, so rows written before this migration — and rows
whose reference is blank — are unaffected.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("branches", "0005_card_closeout"),
        ("catalog", "0007_remove_product_uniq_weighted_code_org_and_more"),
        ("inventory", "0006_kitchenstock"),
        ("organizations", "0005_receipt_settings"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="stockadjustment",
            name="branch",
            field=models.ForeignKey(
                blank=True,
                help_text="Branch whose stock moved. Null only for head-office adjustments.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="stock_adjustments",
                to="branches.branch",
            ),
        ),
        migrations.AddField(
            model_name="stockadjustment",
            name="idempotency_key",
            field=models.CharField(blank=True, db_index=True, default="", max_length=64),
        ),
        migrations.AddConstraint(
            model_name="inventorymovement",
            constraint=models.UniqueConstraint(
                condition=models.Q(movement_type="OPENING_BALANCE") & ~models.Q(reference_id=""),
                fields=("product", "branch", "reference_type", "reference_id"),
                name="uniq_opening_balance_reference",
            ),
        ),
        migrations.AddConstraint(
            model_name="stockadjustment",
            constraint=models.UniqueConstraint(
                condition=~models.Q(idempotency_key=""),
                fields=("product", "branch", "idempotency_key"),
                name="uniq_adjustment_idempotency_key",
            ),
        ),
    ]
