import pytest

from modules.organizations.models import BusinessUnit, Organization
from modules.sales.models import RestaurantOrder

pytestmark = pytest.mark.django_db

URL = "/api/v2/restaurant-orders/"


@pytest.fixture
def restaurant_units(organization, branch, other_branch):
    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    return [
        BusinessUnit.objects.create(
            organization=organization,
            branch=site,
            name="Kitchen",
            code="kitchen",
            unit_type=BusinessUnit.UnitType.RESTAURANT,
        )
        for site in (branch, other_branch)
    ]


def payload(unit, product, reference="test-ref", quantity=1):
    return {
        "branch": str(unit.branch_id),
        "business_unit": str(unit.pk),
        "client_reference": reference,
        "order_type": "DINE_IN",
        "table_reference": "T1",
        "items": [{"product": str(product.pk), "quantity": quantity, "notes": "No sugar"}],
    }


def test_exact_retry_returns_same_order(manager_client, restaurant_units, product):
    data = payload(restaurant_units[0], product)
    first = manager_client.post(URL, data, format="json")
    retry = manager_client.post(URL, data, format="json")

    assert first.status_code == 201, first.data
    assert retry.status_code == 200, retry.data
    assert retry.data["id"] == first.data["id"]
    assert RestaurantOrder.objects.count() == 1


def test_retry_with_different_order_is_rejected(manager_client, restaurant_units, product):
    first = manager_client.post(URL, payload(restaurant_units[0], product), format="json")
    changed = manager_client.post(
        URL, payload(restaurant_units[0], product, quantity=3), format="json"
    )
    assert first.status_code == 201, first.data
    assert changed.status_code == 400, changed.data
    assert "client_reference" in changed.data
    assert RestaurantOrder.objects.count() == 1


def test_reused_reference_does_not_disclose_other_branch(
    manager_client, cashier, restaurant_units, product
):
    own, other = restaurant_units
    first = manager_client.post(URL, payload(other, product), format="json")
    assert first.status_code == 201, first.data

    manager_client.force_authenticate(user=cashier)
    # The posted cashier can only create at their own branch.
    refused = manager_client.post(URL, payload(own, product), format="json")
    assert refused.status_code == 400, refused.data
    assert "id" not in refused.data
    assert "client_reference" in refused.data

    # Even an exact retry directly at the inaccessible branch must be denied.
    denied = manager_client.post(URL, payload(other, product), format="json")
    assert denied.status_code == 403, denied.data
    assert "id" not in denied.data
    assert RestaurantOrder.objects.count() == 1


def test_retail_organization_cannot_create_or_list_restaurant_orders(
    manager_client, restaurant_units, product, organization
):
    data = payload(restaurant_units[0], product)
    existing = manager_client.post(URL, data, format="json")
    assert existing.status_code == 201, existing.data

    organization.business_type = Organization.BusinessType.RETAIL
    organization.save(update_fields=["business_type"])
    response = manager_client.post(URL, payload(restaurant_units[0], product, "new"), format="json")
    assert response.status_code == 400, response.data
    assert manager_client.get(URL).data["count"] == 0


def test_order_at_inactive_branch_is_rejected(
    manager_client, restaurant_units, product, branch
):
    branch.is_active = False
    branch.save(update_fields=["is_active"])
    response = manager_client.post(URL, payload(restaurant_units[0], product), format="json")
    assert response.status_code == 400, response.data
    assert RestaurantOrder.objects.count() == 0
