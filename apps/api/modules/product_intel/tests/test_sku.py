from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, connections, transaction

from modules.catalog.models import Product
from modules.product_intel.sku import allocate_sku, register_product_sku, sku_prefix

pytestmark = pytest.mark.django_db


def test_prefix_is_readable_and_pack_is_explicit():
    assert sku_prefix("Vaseline lotion", "250 ml") == "VAS-250ML"
    assert sku_prefix("Sugar") == "SUG"


def test_automatic_skus_are_sequential_and_stable_on_rename(organization):
    first = allocate_sku(organization=organization, name="Bread 400g")
    second = allocate_sku(organization=organization, name="Bread 400g")
    assert first == "BRE-0001"
    assert second == "BRE-0002"
    product = Product.objects.create(
        organization=organization,
        name="Bread 400g",
        sku=first,
        price=Decimal("60.00"),
        cost_price=Decimal("40.00"),
    )
    register_product_sku(product=product, sku=first)
    product.name = "Renamed bread"
    product.save(update_fields=["name", "updated_at"])
    assert product.sku == first


def test_manual_sku_is_normalized_and_duplicate_checked(organization):
    sku = allocate_sku(organization=organization, name="Milk", requested_sku=" milk-1 ")
    assert sku == "MILK-1"
    Product.objects.create(
        organization=organization,
        name="Milk",
        sku=sku,
        price=Decimal("100.00"),
        cost_price=Decimal("80.00"),
    )
    with pytest.raises(Exception) as error:
        allocate_sku(organization=organization, name="Other", requested_sku="MILK-1")
    assert "already used" in str(error.value)


def test_registry_has_a_database_unique_constraint(organization):
    first = Product.objects.create(
        organization=organization,
        name="One",
        sku="UNIQUE-1",
        price=Decimal("10.00"),
        cost_price=Decimal("5.00"),
    )
    second = Product.objects.create(
        organization=organization,
        name="Two",
        sku="UNIQUE-1",
        price=Decimal("10.00"),
        cost_price=Decimal("5.00"),
    )
    register_product_sku(product=first, sku="UNIQUE-1")
    with pytest.raises(IntegrityError), transaction.atomic():
        register_product_sku(product=second, sku="UNIQUE-1")


@pytest.mark.skipif(connection.vendor != "postgresql", reason="row-lock race requires PostgreSQL")
@pytest.mark.django_db(transaction=True)
def test_concurrent_allocations_do_not_issue_duplicate_skus(organization):
    import threading

    barrier = threading.Barrier(3)
    results = []
    errors = []

    def allocate():
        try:
            barrier.wait()
            with transaction.atomic():
                results.append(allocate_sku(organization=organization, name="Race product"))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            # Each worker has thread-local Django connections. Close them so
            # pytest-django can drop the test database after the race.
            connections.close_all()

    threads = [threading.Thread(target=allocate) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()
    assert not errors
    assert len(set(results)) == 2
