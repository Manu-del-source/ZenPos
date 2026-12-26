from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0007_branch_scoped_opening_stock")]

    operations = [
        migrations.AddField(
            model_name="stockcount",
            name="client_key",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="stockcount",
            name="payload_hash",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="stockcountline",
            name="variance_reason",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddConstraint(
            model_name="stockcount",
            constraint=models.UniqueConstraint(
                condition=models.Q(("client_key__isnull", False)),
                fields=("organization", "client_key"),
                name="uniq_stock_count_org_client_key",
            ),
        ),
    ]
