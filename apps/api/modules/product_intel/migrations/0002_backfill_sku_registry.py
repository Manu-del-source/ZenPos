"""Backfill unambiguous legacy SKUs without renaming any catalogue row."""

from django.db import migrations


def backfill(apps, schema_editor):
    Product = apps.get_model("catalog", "Product")
    Registry = apps.get_model("product_intel", "ProductSkuRegistry")
    products = list(
        Product._base_manager.exclude(sku="").order_by("organization_id", "sku", "created_at")
    )
    counts = {}
    for product in products:
        # Catalogue validation is case-insensitive; do not backfill two legacy
        # rows that would become ambiguous under that same rule.
        key = (product.organization_id, product.sku.casefold())
        counts[key] = counts.get(key, 0) + 1
    for product in products:
        key = (product.organization_id, product.sku.casefold())
        if counts[key] != 1:
            # Legacy duplicates are deliberately preserved for operator review.
            continue
        Registry.objects.get_or_create(
            product_id=product.pk,
            defaults={"organization_id": product.organization_id, "sku": product.sku},
        )


class Migration(migrations.Migration):
    dependencies = [("product_intel", "0001_initial")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
