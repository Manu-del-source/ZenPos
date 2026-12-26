import pytest

from modules.accounts.models import Employee, UserBranchAccess
from modules.catalog.models import ProductBarcode
from modules.product_intel.lookup import settings_for
from modules.purchasing.models import Supplier


@pytest.fixture(autouse=True)
def disable_external_lookup_by_default(db, organization):
    """Tests opt in explicitly; no test may accidentally use the internet."""
    settings = settings_for(organization)
    settings.external_lookup_enabled = False
    settings.save(update_fields=["external_lookup_enabled", "updated_at"])


@pytest.fixture
def inventory_user(make_user, branch):
    user = make_user("intel-inventory", role="INVENTORY_MANAGER")
    UserBranchAccess.objects.create(user=user, branch=branch, is_default=True)
    return user


@pytest.fixture
def inventory_client(api_client, inventory_user):
    api_client.force_authenticate(user=inventory_user)
    return api_client


@pytest.fixture
def storekeeper_user(make_user, branch):
    user = make_user("intel-storekeeper", role="STOREKEEPER")
    UserBranchAccess.objects.create(user=user, branch=branch, is_default=True)
    return user


@pytest.fixture
def storekeeper_client(api_client, storekeeper_user):
    api_client.force_authenticate(user=storekeeper_user)
    return api_client


@pytest.fixture
def inventory_employee(db, organization, branch, inventory_user):
    return Employee.objects.create(
        organization=organization,
        user=inventory_user,
        branch=branch,
        employee_number="INT-001",
        first_name="Inventory",
        last_name="Operator",
    )


@pytest.fixture
def supplier(db, organization):
    return Supplier.objects.create(organization=organization, name="Scan Suppliers")


@pytest.fixture
def scan_product(db, organization):
    from modules.catalog.models import Product

    product = Product.objects.create(
        organization=organization,
        name="Scan Milk",
        sku="SCAN-MILK",
        price="120.00",
        cost_price="80.00",
        stock_level=0,
    )
    ProductBarcode.objects.create(
        organization=organization,
        product=product,
        barcode="4006381333931",
        is_primary=True,
    )
    return product
