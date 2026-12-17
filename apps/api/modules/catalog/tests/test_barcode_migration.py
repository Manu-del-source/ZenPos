"""Exercise the shipped constraint against the preceding schema on PostgreSQL."""
import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = ("catalog", "0003_alter_product_managers")
AFTER = ("catalog", "0004_productbarcode_barcode_not_blank")


@pytest.mark.django_db(transaction=True)
def test_barcode_constraint_migration_preserves_rows_and_rejects_dirty_data(product_barcode):
    original = (product_barcode.pk, product_barcode.barcode, product_barcode.product_id)
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    executor.migrate([BEFORE])
    old_apps = executor.loader.project_state([BEFORE]).apps
    Barcode = old_apps.get_model("catalog", "ProductBarcode")
    bad = Barcode.objects.create(
        organization_id=product_barcode.organization_id,
        product_id=product_barcode.product_id, barcode=" \t",
    )
    try:
        with pytest.raises(IntegrityError, match="barcode_not_blank"):
            MigrationExecutor(connection).migrate([AFTER])
        assert Barcode.objects.filter(pk=bad.pk).exists()  # No silent cleanup/data loss.
    finally:
        Barcode.objects.filter(pk=bad.pk).delete()
        # Restore every app to its latest migration. Restoring only this test's
        # historical target leaves later catalog migrations unapplied, which
        # makes subsequent tests run against a schema that no longer matches
        # the current models.
        MigrationExecutor(connection).migrate(latest)
    retained = Barcode.objects.get(pk=original[0])
    assert (retained.pk, retained.barcode, retained.product_id) == original
