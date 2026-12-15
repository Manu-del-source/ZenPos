import pytest

from modules.accounts.models import Role, UserBranchAccess, UserRole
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
    manager_client, make_user, restaurant_units, product
):
    own, other = restaurant_units
    first = manager_client.post(URL, payload(other, product), format="json")
    assert first.status_code == 201, first.data

    waiter = make_user("posted-waiter", role="WAITER")
    UserBranchAccess.objects.create(user=waiter, branch=own.branch)
    manager_client.force_authenticate(user=waiter)
    # The posted waiter can only create at their own branch.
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



def test_waiter_kitchen_cashier_have_separate_authority(
    api_client, make_user, organization, restaurant_units, product
):
    own, _ = restaurant_units
    waiter = make_user("waiter", role="WAITER")
    cook = make_user("cook", role="KITCHEN_STAFF")
    cashier = make_user("restaurant-cashier", role="CASHIER")
    for staff in (waiter, cook, cashier):
        UserBranchAccess.objects.create(user=staff, branch=own.branch)

    api_client.force_authenticate(user=waiter)
    profile = api_client.get("/api/v2/auth/me/")
    assert profile.data["business_type"] == organization.business_type
    assert "sales.create" not in profile.data["permissions"]
    menu = api_client.get(f"{URL}menu/", {"branch": str(own.branch_id)})
    assert menu.status_code == 200, menu.data
    assert menu.data["results"][0]["id"] == str(product.pk)
    assert "cost_price" not in menu.data["results"][0]
    assert api_client.get("/api/v2/products/").status_code == 403
    assert api_client.post("/api/v2/sales/", {}, format="json").status_code == 403
    created = api_client.post(URL, payload(own, product), format="json")
    assert created.status_code == 201, created.data
    order_id = created.data["id"]
    order_url = f"{URL}{order_id}/"
    assert api_client.post(f"{order_url}ready/", {}, format="json").status_code == 403
    assert api_client.post(f"{order_url}cancel/", {}, format="json").status_code == 403

    api_client.force_authenticate(user=cook)
    assert api_client.get(URL).status_code == 403
    assert api_client.get(f"{URL}menu/", {"branch": str(own.branch_id)}).status_code == 403
    assert api_client.get(f"{URL}kitchen/").data["count"] == 0
    assert api_client.post(URL, payload(own, product, "cook"), format="json").status_code == 403
    assert api_client.post(f"{order_url}send/", {}, format="json").status_code == 403
    assert api_client.post("/api/v2/sales/", {}, format="json").status_code == 403

    api_client.force_authenticate(user=waiter)
    sent = api_client.post(f"{order_url}send/", {}, format="json")
    assert sent.status_code == 200, sent.data

    api_client.force_authenticate(user=cook)
    tickets = api_client.get(f"{URL}kitchen/")
    assert tickets.status_code == 200, tickets.data
    ticket = tickets.data["results"][0]
    assert ticket["id"] == order_id
    assert ticket["items"][0]["notes"] == "No sugar"
    assert "total_amount" not in ticket
    assert "unit_price" not in ticket["items"][0]
    ready = api_client.post(f"{order_url}ready/", {}, format="json")
    assert ready.status_code == 200, ready.data
    assert "total_amount" not in ready.data
    assert api_client.post(f"{order_url}serve/", {}, format="json").status_code == 403

    api_client.force_authenticate(user=cashier)
    assert api_client.get(URL).status_code == 200
    assert api_client.post(URL, payload(own, product, "cashier"), format="json").status_code == 403
    assert api_client.post(f"{order_url}serve/", {}, format="json").status_code == 403
    assert api_client.get(f"{URL}kitchen/").status_code == 403

    api_client.force_authenticate(user=waiter)
    served = api_client.post(f"{order_url}serve/", {}, format="json")
    assert served.status_code == 200, served.data
    assert served.data["status"] == RestaurantOrder.Status.SERVED
    api_client.force_authenticate(user=cook)
    assert api_client.get(f"{URL}kitchen/").data["count"] == 0


def test_kitchen_role_grant_is_branch_scoped(
    manager_client, make_user, restaurant_units, product
):
    own, other = restaurant_units
    created = []
    for index, unit in enumerate((own, other)):
        response = manager_client.post(URL, payload(unit, product, f"ref-{index}"), format="json")
        assert response.status_code == 201, response.data
        order_id = response.data["id"]
        response = manager_client.post(f"{URL}{order_id}/send/", {}, format="json")
        assert response.status_code == 200, response.data
        created.append(order_id)

    # A role scoped to one branch must narrow reads and writes, even when
    # the user has no separate branch posting.
    cook = make_user("branch-cook")
    role = Role.objects.get(organization__isnull=True, name="KITCHEN_STAFF")
    UserRole.objects.create(user=cook, role=role, branch=own.branch)
    manager_client.force_authenticate(user=cook)
    response = manager_client.get(f"{URL}kitchen/")
    assert response.status_code == 200, response.data
    assert [row["id"] for row in response.data["results"]] == [created[0]]
    assert manager_client.post(f"{URL}{created[1]}/ready/", {}, format="json").status_code == 404
    assert manager_client.post(f"{URL}{created[0]}/ready/", {}, format="json").status_code == 200


def test_waiter_menu_rejects_other_branch_and_invalid_uuid(
    api_client, make_user, restaurant_units, product
):
    own, other = restaurant_units
    waiter = make_user("limited-waiter", role="WAITER")
    UserBranchAccess.objects.create(user=waiter, branch=own.branch)
    api_client.force_authenticate(user=waiter)
    assert api_client.get(f"{URL}menu/", {"branch": str(other.branch_id)}).status_code == 403
    assert api_client.get(f"{URL}menu/", {"branch": "invalid"}).status_code == 400
    result = api_client.get(f"{URL}menu/", {"branch": str(own.branch_id), "search": product.sku})
    assert result.status_code == 200, result.data
    assert result.data["count"] == 1
