from decimal import Decimal

import pytest

from modules.inventory.models import InventoryMovement
from modules.organizations.models import BusinessUnit
from modules.sales.models import RestaurantOrder


ORDERS_URL = "/api/v2/restaurant-orders/"


@pytest.fixture
def restaurant_unit(organization, branch):
    return BusinessUnit.objects.create(
        organization=organization,
        branch=branch,
        name="Restaurant",
        code="restaurant-orders-test",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )


def order_payload(branch, unit, product, **overrides):
    payload = {
        "branch": str(branch.pk),
        "business_unit": str(unit.pk),
        "order_type": "DINE_IN",
        "table_reference": "Table 4",
        "items": [{"product": str(product.pk), "quantity": 2}],
    }
    payload.update(overrides)
    return payload


@pytest.mark.django_db
class TestRestaurantOrders:
    def test_create_order_prices_from_shared_catalogue_without_deducting_stock(
        self, authenticated_client, branch, restaurant_unit, product
    ):
        response = authenticated_client.post(
            ORDERS_URL,
            order_payload(branch, restaurant_unit, product),
            format="json",
        )

        assert response.status_code == 201, response.data
        order = RestaurantOrder.objects.get()
        assert order.organization_id == branch.organization_id
        assert order.branch_id == branch.pk
        assert order.business_unit_id == restaurant_unit.pk
        assert order.status == RestaurantOrder.Status.OPEN
        assert order.subtotal_amount == Decimal("200.00")
        assert order.total_amount == Decimal("200.00")
        assert order.items.get().unit_price == Decimal("100.00")
        assert InventoryMovement.objects.count() == 0
        product.refresh_from_db()
        assert product.stock_level == 50

    def test_retried_client_reference_returns_the_original_order(
        self, authenticated_client, branch, restaurant_unit, product
    ):
        payload = order_payload(branch, restaurant_unit, product)
        payload["client_reference"] = "waiter-device-order-001"

        first = authenticated_client.post(ORDERS_URL, payload, format="json")
        retry = authenticated_client.post(ORDERS_URL, payload, format="json")

        assert first.status_code == 201, first.data
        assert retry.status_code == 200, retry.data
        assert retry.data["id"] == first.data["id"]
        assert RestaurantOrder.objects.count() == 1
        assert RestaurantOrder.objects.get().items.count() == 1

    def test_dine_in_requires_table_reference(
        self, authenticated_client, branch, restaurant_unit, product
    ):
        payload = order_payload(
            branch, restaurant_unit, product, table_reference=""
        )
        response = authenticated_client.post(ORDERS_URL, payload, format="json")

        assert response.status_code == 400
        assert "table_reference" in response.data
        assert RestaurantOrder.objects.count() == 0

    def test_takeaway_rejects_table_reference(
        self, authenticated_client, branch, restaurant_unit, product
    ):
        payload = order_payload(
            branch, restaurant_unit, product,
            order_type="TAKEAWAY", table_reference="Table 4",
        )
        response = authenticated_client.post(ORDERS_URL, payload, format="json")

        assert response.status_code == 400
        assert "table_reference" in response.data
        assert RestaurantOrder.objects.count() == 0

    def test_order_lifecycle_rejects_invalid_transitions(
        self, authenticated_client, branch, restaurant_unit, product
    ):
        created = authenticated_client.post(
            ORDERS_URL,
            order_payload(branch, restaurant_unit, product),
            format="json",
        )
        assert created.status_code == 201, created.data
        order_id = created.data["id"]

        invalid = authenticated_client.post(f"{ORDERS_URL}{order_id}/ready/", {}, format="json")
        assert invalid.status_code == 400
        assert RestaurantOrder.objects.get(pk=order_id).status == RestaurantOrder.Status.OPEN

        sent = authenticated_client.post(f"{ORDERS_URL}{order_id}/send/", {}, format="json")
        assert sent.status_code == 200, sent.data
        ready = authenticated_client.post(f"{ORDERS_URL}{order_id}/ready/", {}, format="json")
        assert ready.status_code == 200, ready.data
        served = authenticated_client.post(f"{ORDERS_URL}{order_id}/serve/", {}, format="json")
        assert served.status_code == 200, served.data
        assert RestaurantOrder.objects.get(pk=order_id).status == RestaurantOrder.Status.SERVED

        cannot_cancel = authenticated_client.post(
            f"{ORDERS_URL}{order_id}/cancel/", {"reason": "Too late"}, format="json"
        )
        assert cannot_cancel.status_code == 400
        assert RestaurantOrder.objects.get(pk=order_id).status == RestaurantOrder.Status.SERVED

    def test_takeaway_order_can_be_created_without_a_table(
        self, authenticated_client, branch, restaurant_unit, product
    ):
        response = authenticated_client.post(
            ORDERS_URL,
            order_payload(
                branch, restaurant_unit, product,
                order_type="TAKEAWAY", table_reference="",
            ),
            format="json",
        )

        assert response.status_code == 201, response.data
        assert response.data["order_type"] == "TAKEAWAY"
        assert response.data["table_reference"] == ""

    def test_non_restaurant_business_unit_is_rejected(
        self, authenticated_client, branch, product
    ):
        retail = branch.business_units.get(code="retail")
        response = authenticated_client.post(
            ORDERS_URL,
            order_payload(branch, retail, product),
            format="json",
        )

        assert response.status_code == 400
        assert "business_unit" in response.data
        assert RestaurantOrder.objects.count() == 0

    def test_another_organizations_product_cannot_be_added(
        self, authenticated_client, branch, restaurant_unit, foreign_product
    ):
        response = authenticated_client.post(
            ORDERS_URL,
            order_payload(branch, restaurant_unit, foreign_product),
            format="json",
        )

        assert response.status_code == 400
        assert RestaurantOrder.objects.count() == 0

    def test_order_list_is_tenant_scoped(self, authenticated_client, rival_user):
        response = authenticated_client.get(ORDERS_URL)
        assert response.status_code == 200
        assert response.data["count"] == 0
