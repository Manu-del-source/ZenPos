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


def test_order_at_inactive_branch_is_rejected(manager_client, restaurant_units, product, branch):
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


def test_kitchen_role_grant_is_branch_scoped(manager_client, make_user, restaurant_units, product):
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


@pytest.fixture
def open_till(till, cashier):
    from modules.branches.models import CashSession

    CashSession.objects.create(
        till=till,
        organization=till.organization,
        branch=till.branch,
        opened_by=cashier,
    )
    return till


def served_order(client, unit, product, *, quantity=2):
    response = client.post(URL, payload(unit, product, quantity=quantity), format="json")
    assert response.status_code == 201, response.data
    order_url = f"{URL}{response.data['id']}/"
    for action in ("send", "ready", "serve"):
        response = client.post(f"{order_url}{action}/", {}, format="json")
        assert response.status_code == 200, response.data
    return order_url, response.data


def test_cash_checkout_preserves_snapshot_records_shift_and_is_idempotent(
    manager_client, cashier, open_till, restaurant_units, product
):
    from decimal import Decimal

    from modules.branches.models import CashMovement
    from modules.inventory.models import InventoryMovement
    from modules.payments.models import Payment
    from modules.sales.models import Sale

    order_url, order = served_order(manager_client, restaurant_units[0], product)
    assert order["billing"]["status"] == "UNBILLED"
    product.price = Decimal("175.00")
    product.save(update_fields=["price"])
    manager_client.force_authenticate(user=cashier)
    data = {
        "payment_method": "CASH",
        "cash_received": "250.00",
        "till": str(open_till.pk),
        "total_amount": "0.01",
        "items": [],  # ignored; only the server snapshot wins
    }
    first = manager_client.post(f"{order_url}checkout/", data, format="json")
    assert first.status_code == 201, first.data
    assert first.data["billing"]["status"] == "PAID"
    retry = manager_client.post(f"{order_url}checkout/", data, format="json")
    assert retry.status_code == 200, retry.data
    assert retry.data["billing"]["sale_id"] == first.data["billing"]["sale_id"]
    assert Sale.objects.count() == 1
    sale = Sale.objects.get(pk=first.data["billing"]["sale_id"])
    assert sale.total_amount == Decimal("200.00")
    assert sale.items.get().unit_price == Decimal("100.00")
    assert sale.cashier_id == cashier.pk
    assert sale.business_unit_id == restaurant_units[0].pk
    assert sale.till_id == open_till.pk
    assert sale.cash_session.opened_by_id == cashier.pk
    assert sale.payments.get().status == Payment.Status.COMPLETED
    assert CashMovement.objects.get(source=CashMovement.Source.SALE).amount == Decimal("200.00")
    assert (
        InventoryMovement.objects.filter(reference_type="sale", reference_id=str(sale.pk)).count()
        == 1
    )
    product.refresh_from_db()
    assert product.stock_level == 48
    # The original receipt is accessible through the existing sale endpoint.
    receipt = manager_client.get(f"/api/v2/sales/{sale.pk}/receipt/")
    assert receipt.status_code == 200


def test_checkout_requires_served_order_open_own_shift_and_sufficient_cash(
    manager_client, cashier, till, restaurant_units, product, make_user
):
    from modules.branches.models import CashSession
    from modules.sales.models import Sale

    created = manager_client.post(URL, payload(restaurant_units[0], product), format="json")
    order_url = f"{URL}{created.data['id']}/"
    data = {"payment_method": "CASH", "cash_received": "100.00", "till": str(till.pk)}
    assert manager_client.post(f"{order_url}checkout/", data, format="json").status_code == 400
    for action in ("send", "ready", "serve"):
        assert manager_client.post(f"{order_url}{action}/", {}, format="json").status_code == 200
    manager_client.force_authenticate(user=cashier)
    assert manager_client.post(f"{order_url}checkout/", data, format="json").status_code == 400
    other = make_user("other-shift-cashier", role="CASHIER")
    session = CashSession.objects.create(
        till=till,
        organization=till.organization,
        branch=till.branch,
        opened_by=other,
    )
    assert manager_client.post(f"{order_url}checkout/", data, format="json").status_code == 400
    session.opened_by = cashier
    session.save(update_fields=["opened_by"])
    insufficient = manager_client.post(
        f"{order_url}checkout/", data | {"cash_received": "99.99"}, format="json"
    )
    assert insufficient.status_code == 400, insufficient.data
    assert Sale.objects.count() == 0
    assert RestaurantOrder.objects.get().sale_id is None


def test_checkout_rejects_cross_branch_and_waiter(
    manager_client, cashier, open_till, restaurant_units, product, make_user, rival_user
):
    own, other = restaurant_units
    order_url, _ = served_order(manager_client, own, product)
    created = manager_client.post(URL, payload(other, product, "other"), format="json")
    assert created.status_code == 201, created.data
    other_url = f"{URL}{created.data['id']}/"
    data = {"payment_method": "CASH", "cash_received": "200.00", "till": str(open_till.pk)}
    manager_client.force_authenticate(user=cashier)
    assert manager_client.post(f"{other_url}checkout/", data, format="json").status_code == 404
    manager_client.force_authenticate(user=make_user("billing-waiter", role="WAITER"))
    assert manager_client.post(f"{order_url}checkout/", data, format="json").status_code == 403
    manager_client.force_authenticate(user=rival_user)
    assert manager_client.post(f"{order_url}checkout/", data, format="json").status_code == 404


def test_mpesa_checkout_links_unpaid_sale_and_uses_verified_payment_ledger(
    manager_client, cashier, open_till, restaurant_units, product, make_user
):
    from modules.payments.models import Payment
    from modules.sales.models import Sale

    order_url, _ = served_order(manager_client, restaurant_units[0], product)
    manager_client.force_authenticate(user=cashier)
    data = {"payment_method": "MPESA", "till": str(open_till.pk)}
    first = manager_client.post(f"{order_url}checkout/", data, format="json")
    assert first.status_code == 201, first.data
    billing = first.data["billing"]
    assert billing["status"] == "UNPAID"
    sale = Sale.objects.get(pk=billing["sale_id"])
    assert not sale.payments.exists()
    assert manager_client.post(f"{order_url}checkout/", data, format="json").status_code == 200
    assert Sale.objects.count() == 1
    mismatch = manager_client.post(
        f"{order_url}checkout/",
        data | {"payment_method": "CASH", "cash_received": "200.00"},
        format="json",
    )
    assert mismatch.status_code == 400
    # No cross-method fallback through the normal payments endpoint.
    cash = manager_client.post(
        "/api/v2/payments/", {"sale": str(sale.pk), "method": "CASH"}, format="json"
    )
    assert cash.status_code == 400, cash.data
    # Simulate persisted provider statuses without calling a live gateway.
    payment = Payment.objects.create(
        sale=sale,
        method=Payment.Method.MPESA,
        amount=sale.total_amount,
    )
    pending = manager_client.get(order_url).data["billing"]
    assert pending["status"] == "PENDING"
    assert pending["pending_payment_id"] == str(payment.pk)
    payment.status = Payment.Status.FAILED
    payment.save(update_fields=["status"])
    assert manager_client.get(order_url).data["billing"]["status"] == "FAILED"
    payment.status = Payment.Status.COMPLETED
    payment.save(update_fields=["status"])
    assert manager_client.get(order_url).data["billing"]["status"] == "PAID"
    manager_client.force_authenticate(user=make_user("bill-view-waiter", role="WAITER"))
    assert manager_client.get(order_url).data["billing"] == {"status": "PAID"}


def test_fractional_mpesa_bill_rejected_before_sale_creation(
    manager_client, cashier, open_till, restaurant_units, make_product
):
    from modules.sales.models import Sale

    product = make_product(price="100.25")
    order_url, _ = served_order(manager_client, restaurant_units[0], product)
    manager_client.force_authenticate(user=cashier)
    response = manager_client.post(
        f"{order_url}checkout/",
        {"payment_method": "MPESA", "till": str(open_till.pk)},
        format="json",
    )
    # 2 x 100.25 is 200.50; provider rounding would change the bill.
    assert response.status_code == 400, response.data
    assert Sale.objects.count() == 0
