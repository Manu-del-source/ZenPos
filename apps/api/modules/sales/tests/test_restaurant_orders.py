import pytest

from modules.accounts.models import Role, UserBranchAccess, UserRole
from modules.organizations.models import BusinessUnit, Organization
from modules.sales.models import RestaurantMenuEntry, RestaurantOrder, RestaurantTable

pytestmark = pytest.mark.django_db

URL = "/api/v2/restaurant-orders/"


@pytest.fixture
def restaurant_units(organization, branch, other_branch, product):
    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    units = [
        BusinessUnit.objects.create(
            organization=organization,
            branch=site,
            name="Kitchen",
            code="kitchen",
            unit_type=BusinessUnit.UnitType.RESTAURANT,
        )
        for site in (branch, other_branch)
    ]
    for unit in units:
        RestaurantTable.objects.create(business_unit=unit, name="T1", capacity=4)
        RestaurantMenuEntry.objects.create(business_unit=unit, product=product, section="Drinks")
    return units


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


def test_cashier_order_search_respects_branch_and_status(
    manager_client, cashier, restaurant_units, product
):
    own, other = restaurant_units
    created = manager_client.post(URL, payload(own, product), format="json")
    foreign = manager_client.post(URL, payload(other, product, "other-order"), format="json")
    assert created.status_code == foreign.status_code == 201
    manager_client.force_authenticate(user=cashier)
    for search in ("t1", created.data["order_number"]):
        results = manager_client.get(URL, {"search": search}).data["results"]
        assert [row["id"] for row in results] == [created.data["id"]]
    assert manager_client.get(URL, {"search": "missing"}).data["count"] == 0
    assert manager_client.get(URL, {"search": "T1", "status": "SERVED"}).data["count"] == 0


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
    menu = api_client.get(
        f"{URL}menu/", {"branch": str(own.branch_id), "business_unit": str(own.pk)}
    )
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
    assert (
        api_client.get(
            f"{URL}menu/", {"branch": str(own.branch_id), "business_unit": str(own.pk)}
        ).status_code
        == 403
    )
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
    assert api_client.get("/api/v2/products/").status_code == 403
    assert api_client.get("/api/v2/inventory-movements/").status_code == 403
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
    assert (
        api_client.get(
            f"{URL}menu/", {"branch": str(other.branch_id), "business_unit": str(other.pk)}
        ).status_code
        == 403
    )
    assert api_client.get(f"{URL}menu/", {"branch": "invalid"}).status_code == 400
    result = api_client.get(
        f"{URL}menu/",
        {"branch": str(own.branch_id), "business_unit": str(own.pk), "search": product.sku},
    )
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


def test_assigned_restaurant_till_only_finds_exact_served_slips(
    manager_client, cashier, till, restaurant_units, product
):
    from modules.accounts.models import Employee

    unit, other = restaurant_units
    _, served = served_order(manager_client, unit, product)
    other_order = manager_client.post(URL, payload(other, product, "other"), format="json")
    assert other_order.status_code == 201
    for action in ("send", "ready", "serve"):
        response = manager_client.post(
            f"{URL}{other_order.data['id']}/{action}/", {}, format="json"
        )
        assert response.status_code == 200
    takeaway = {**payload(unit, product, "next"), "order_type": "TAKEAWAY", "table_reference": ""}
    draft = manager_client.post(URL, takeaway, format="json")
    assert draft.status_code == 201
    Employee.objects.create(
        organization=unit.organization,
        branch=unit.branch,
        assigned_unit=unit,
        assigned_till=till,
        employee_number="RC1",
        user=cashier,
        first_name="Test",
        last_name="Cashier",
    )
    manager_client.force_authenticate(user=cashier)
    number = served["order_number"]
    for params in (
        {},
        {"search": "T1"},
        {"order_number": ""},
        {"order_number": number[:-1]},
        {"order_number": "T1"},
        {"order_number": draft.data["order_number"]},
        {"order_number": other_order.data["order_number"]},
        {"order_number": number, "business_unit": str(other.pk)},
    ):
        assert manager_client.get(URL, params).data["count"] == 0
    result = manager_client.get(
        URL, {"business_unit": str(unit.pk), "order_number": number.lower()}
    )
    assert result.data["count"] == 1
    assert result.data["results"][0]["id"] == served["id"]
    assert result.data["results"][0]["total_amount"] == served["total_amount"]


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
    lookup = manager_client.get(URL, {"order_number": order["order_number"]})
    assert lookup.data["results"][0]["billing"]["status"] == "PAID"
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

    def occupied():
        response = manager_client.get(
            "/api/v2/restaurant-tables/", {"business_unit": str(restaurant_units[0].pk)}
        )
        assert response.status_code == 200, response.data
        return response.data["results"][0]["occupied"]

    manager_client.force_authenticate(user=cashier)
    data = {"payment_method": "MPESA", "till": str(open_till.pk)}
    first = manager_client.post(f"{order_url}checkout/", data, format="json")
    assert first.status_code == 201, first.data
    billing = first.data["billing"]
    assert billing["status"] == "UNPAID"
    assert occupied() is True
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
    assert occupied() is True
    assert pending["pending_payment_id"] == str(payment.pk)
    payment.status = Payment.Status.FAILED
    payment.save(update_fields=["status"])
    assert manager_client.get(order_url).data["billing"]["status"] == "FAILED"
    assert occupied() is True
    payment.status = Payment.Status.COMPLETED
    payment.save(update_fields=["status"])
    assert manager_client.get(order_url).data["billing"]["status"] == "PAID"
    assert occupied() is False
    manager_client.force_authenticate(user=make_user("bill-view-waiter", role="WAITER"))
    assert manager_client.get(order_url).data["billing"] == {"status": "PAID"}


def test_fractional_mpesa_bill_rejected_before_sale_creation(
    manager_client, cashier, open_till, restaurant_units, make_product
):
    from modules.sales.models import Sale

    product = make_product(price="100.25")
    RestaurantMenuEntry.objects.create(business_unit=restaurant_units[0], product=product)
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


def test_fractional_restaurant_bill_can_be_manually_confirmed_without_stk(
    manager_client, cashier, open_till, restaurant_units, make_product,
):
    from modules.payments.models import Payment
    from modules.sales.models import Sale

    product = make_product(price="100.25")
    RestaurantMenuEntry.objects.create(business_unit=restaurant_units[0], product=product)
    order_url, _ = served_order(manager_client, restaurant_units[0], product)
    manager_client.force_authenticate(user=cashier)
    checkout = manager_client.post(f"{order_url}checkout/", {
        "payment_method": "MPESA", "manual_confirmation": True, "till": str(open_till.pk),
    }, format="json")
    assert checkout.status_code == 201, checkout.data
    sale = Sale.objects.get(pk=checkout.data["billing"]["sale_id"])
    assert sale.total_amount == 200.50
    payment = manager_client.post("/api/v2/payments/manual-confirm/", {
        "sale": sale.pk, "amount": "200.50",
    }, format="json")
    assert payment.status_code == 201, payment.data
    assert payment.data["source"] == "MANUAL"
    assert payment.data["provider_reference"] == ""
    assert not Payment.objects.get(pk=payment.data["id"]).attempts.exists()
    assert manager_client.get(order_url).data["billing"]["status"] == "PAID"


TABLES = "/api/v2/restaurant-tables/"
MENU = "/api/v2/restaurant-menu/"


def test_manager_manages_tables_and_menu_but_waiter_cannot(
    manager_client, make_user, restaurant_units, product, make_product, foreign_product
):
    unit, other = restaurant_units
    table = manager_client.post(
        TABLES, {"business_unit": str(unit.pk), "name": "T2", "capacity": 6}, format="json"
    )
    assert table.status_code == 201, table.data
    duplicate = manager_client.post(
        TABLES, {"business_unit": str(unit.pk), "name": "t2", "capacity": 2}, format="json"
    )
    assert duplicate.status_code == 400, duplicate.data
    assert (
        manager_client.patch(
            f"{TABLES}{table.data['id']}/", {"business_unit": str(other.pk)}, format="json"
        ).status_code
        == 400
    )
    assert (
        manager_client.patch(
            f"{TABLES}{table.data['id']}/", {"capacity": 8}, format="json"
        ).status_code
        == 200
    )

    new = make_product(name="Coffee")
    data = {"business_unit": str(unit.pk), "product": str(new.pk), "section": "Drinks"}
    entry = manager_client.post(MENU, data, format="json")
    assert entry.status_code == 201, entry.data
    assert manager_client.post(MENU, data, format="json").status_code == 400
    assert (
        manager_client.post(
            MENU, data | {"product": str(foreign_product.pk)}, format="json"
        ).status_code
        == 400
    )

    manager_client.force_authenticate(user=make_user("setup-waiter", role="WAITER"))
    assert manager_client.get(TABLES, {"business_unit": str(unit.pk)}).status_code == 200
    assert manager_client.get(MENU).status_code == 403
    assert (
        manager_client.post(
            TABLES, {"business_unit": str(unit.pk), "name": "T3", "capacity": 2}, format="json"
        ).status_code
        == 403
    )
    assert (
        manager_client.patch(
            f"{TABLES}{table.data['id']}/", {"capacity": 2}, format="json"
        ).status_code
        == 403
    )
    assert manager_client.post(MENU, data, format="json").status_code == 403


def test_menu_is_department_specific_and_server_rejects_unlisted_product(
    manager_client, restaurant_units, product, make_product
):
    unit, other = restaurant_units
    retail_only = make_product(name="Laundry soap")
    food = make_product(name="Chips")
    entry = RestaurantMenuEntry.objects.create(business_unit=unit, product=food, section="Food")
    result = manager_client.get(
        f"{URL}menu/", {"branch": str(unit.branch_id), "business_unit": str(unit.pk)}
    )
    assert result.status_code == 200, result.data
    assert {row["id"] for row in result.data["results"]} == {str(product.pk), str(food.pk)}
    assert (
        next(row for row in result.data["results"] if row["id"] == str(food.pk))["section"]
        == "Food"
    )
    result = manager_client.get(
        f"{URL}menu/", {"branch": str(other.branch_id), "business_unit": str(other.pk)}
    )
    assert {row["id"] for row in result.data["results"]} == {str(product.pk)}
    rejected = manager_client.post(URL, payload(unit, retail_only), format="json")
    assert rejected.status_code == 400, rejected.data
    assert RestaurantOrder.objects.count() == 0

    first = manager_client.post(URL, payload(unit, food), format="json")
    assert first.status_code == 201, first.data
    entry.is_active = False
    entry.save(update_fields=["is_active"])
    replay = manager_client.post(URL, payload(unit, food), format="json")
    assert replay.status_code == 200, replay.data
    assert replay.data["id"] == first.data["id"]
    # A fresh takeaway order cannot bypass the menu validation.
    data = payload(unit, food, "different") | {"order_type": "TAKEAWAY", "table_reference": ""}
    assert manager_client.post(URL, data, format="json").status_code == 400


def test_table_occupancy_cancellation_and_checkout(
    manager_client, restaurant_units, product, cashier, open_till
):
    unit, other = restaurant_units
    table = unit.restaurant_tables.get()
    data = payload(unit, product) | {"table": str(table.pk), "table_reference": ""}
    first = manager_client.post(URL, data, format="json")
    assert first.status_code == 201, first.data
    assert first.json()["table"] == str(table.pk)
    assert first.data["table_reference"] == "T1"
    retry = manager_client.post(URL, data, format="json")
    assert retry.status_code == 200, retry.data

    result = manager_client.get(TABLES, {"business_unit": str(unit.pk)})
    assert result.data["results"][0]["occupied"] is True
    assert (
        manager_client.post(URL, data | {"client_reference": "another"}, format="json").status_code
        == 400
    )
    assert (
        manager_client.patch(
            f"{TABLES}{table.pk}/", {"is_active": False}, format="json"
        ).status_code
        == 400
    )
    assert (
        manager_client.post(
            URL,
            data
            | {"client_reference": "bad-table", "table": str(other.restaurant_tables.get().pk)},
            format="json",
        ).status_code
        == 400
    )
    order_url = f"{URL}{first.data['id']}/"
    assert (
        manager_client.post(
            f"{order_url}cancel/", {"reason": "Customer left"}, format="json"
        ).status_code
        == 200
    )
    assert (
        manager_client.get(TABLES, {"business_unit": str(unit.pk)}).data["results"][0]["occupied"]
        is False
    )

    second = manager_client.post(URL, data | {"client_reference": "second"}, format="json")
    assert second.status_code == 201, second.data
    second_url = f"{URL}{second.data['id']}/"
    for action in ("send", "ready", "serve"):
        assert manager_client.post(f"{second_url}{action}/", {}, format="json").status_code == 200
    assert (
        manager_client.get(TABLES, {"business_unit": str(unit.pk)}).data["results"][0]["occupied"]
        is True
    )
    manager_client.force_authenticate(user=cashier)
    paid = manager_client.post(
        f"{second_url}checkout/",
        {"payment_method": "CASH", "cash_received": "100.00", "till": str(open_till.pk)},
        format="json",
    )
    assert paid.status_code == 201, paid.data
    assert (
        manager_client.get(TABLES, {"business_unit": str(unit.pk)}).data["results"][0]["occupied"]
        is False
    )


def test_setup_respects_branch_and_tenant_scope(
    manager_client, make_user, restaurant_units, rival_user, product
):
    own, other = restaurant_units
    manager = make_user("posted-restaurant-manager", role="MANAGER")
    UserBranchAccess.objects.create(user=manager, branch=own.branch)
    manager_client.force_authenticate(user=manager)
    assert manager_client.get(TABLES, {"business_unit": str(other.pk)}).data["count"] == 0
    assert (
        manager_client.post(
            TABLES, {"business_unit": str(other.pk), "name": "T2", "capacity": 4}, format="json"
        ).status_code
        == 403
    )
    assert (
        manager_client.patch(
            f"{TABLES}{other.restaurant_tables.get().pk}/", {"capacity": 2}, format="json"
        ).status_code
        == 404
    )
    manager_client.force_authenticate(user=rival_user)
    assert manager_client.get(TABLES).data["count"] == 0
    assert (
        manager_client.post(
            MENU, {"business_unit": str(own.pk), "product": str(product.pk)}, format="json"
        ).status_code
        == 400
    )


def test_kitchen_transfer_and_dispatch(admin_client, restaurant_units, branch, product, cashier):
    from decimal import Decimal

    from modules.catalog.models import Product, Unit
    from modules.inventory.models import BranchStock
    from modules.inventory.services import available_for_sale

    unit, _ = restaurant_units
    product.unit = Unit.objects.create(
        organization=branch.organization, name="Litre", abbreviation="L", allows_fraction=True
    )
    product.save(update_fields=["unit"])
    stock = BranchStock.objects.create(
        organization=branch.organization, branch=branch, product=product, quantity=50
    )
    scope = {"business_unit": str(unit.pk)}
    move = scope | {
        "product": str(product.pk),
        "quantity": "10",
        "direction": "TO_KITCHEN",
        "expected_kitchen": "0",
    }
    url = MENU + "transfer-ingredient/"
    response = admin_client.post(url, move, format="json")
    assert response.status_code == 200, response.data
    assert admin_client.post(url, move, format="json").status_code == 400
    assert (
        admin_client.post(
            url, move | {"quantity": "41", "expected_kitchen": "10"}, format="json"
        ).status_code
        == 400
    )
    assert available_for_sale(product, branch) == 40
    dish = scope | {
        "name": "Milk tea",
        "price": "70",
        "cost_price": "25",
        "section": "Drinks",
        "ingredients": [{"ingredient": str(product.pk), "quantity": "0.150"}],
    }
    response = admin_client.post(MENU + "add-dish/", dish, format="json")
    assert response.status_code == 201, response.data
    served_order(admin_client, unit, Product.objects.get(pk=response.data["product"]))
    stock.refresh_from_db()
    assert stock.quantity == Decimal("49.700")
    assert stock.kitchens.get().quantity == Decimal("9.700")
    assert available_for_sale(product, branch) == 40
    response = admin_client.get(MENU + "kitchen-stock/", scope)
    assert response.data["results"][0]["separate"]
    response = admin_client.post(
        url,
        move | {"direction": "TO_STORE", "quantity": "2", "expected_kitchen": "9.700"},
        format="json",
    )
    assert response.status_code == 200
    assert available_for_sale(product, branch) == 42
    admin_client.force_authenticate(user=cashier)
    assert admin_client.post(url, move, format="json").status_code == 403


def test_invalid_dish_rolls_back_catalogue_product(admin_client, restaurant_units, product):
    from modules.catalog.models import Product

    data = {
        "business_unit": str(restaurant_units[0].pk),
        "name": "Test dish",
        "section": "Food",
        "price": "50",
        "cost_price": "10",
        "ingredients": [{"ingredient": str(product.pk), "quantity": "0"}],
    }
    assert admin_client.post(MENU + "add-dish/", data, format="json").status_code == 400
    assert not Product.objects.filter(name="Test dish").exists()


def test_create_recipe_ingredient(admin_client, restaurant_units, branch, cashier):
    from decimal import Decimal

    from modules.catalog.models import Product
    from modules.inventory.models import BranchStock

    url = MENU + "add-ingredient/"
    data = {
        "business_unit": str(restaurant_units[0].pk),
        "name": "Rice",
        "abbreviation": "kg",
        "opening": "5.250",
        "cost_price": "100",
        "price": "150",
    }
    response = admin_client.post(url, data, format="json")
    assert response.status_code == 201, response.data
    rice = Product.objects.get(pk=response.data["id"])
    assert rice.track_inventory and rice.unit.allows_fraction
    assert BranchStock.objects.get(product=rice, branch=branch).quantity == Decimal("5.250")
    assert admin_client.post(url, data, format="json").status_code == 400
    invalid = data | {"name": "Egg", "abbreviation": "pc"}
    assert admin_client.post(url, invalid, format="json").status_code == 400
    assert not Product.objects.filter(name="Egg").exists()
    admin_client.force_authenticate(user=cashier)
    assert admin_client.post(url, data, format="json").status_code == 403


def test_dine_in_without_table_and_optional_table_validation(
    manager_client, restaurant_units, product
):
    unit, _ = restaurant_units
    data = payload(unit, product, "counter-dine-in") | {"table_reference": "", "table": None}
    response = manager_client.post(URL, data, format="json")
    assert response.status_code == 201, response.data
    assert response.data["table"] is None
    assert response.data["table_reference"] == ""
    retry = manager_client.post(URL, data, format="json")
    assert retry.data["id"] == response.data["id"]
    invalid = manager_client.post(
        URL,
        data | {"client_reference": "unknown-table", "table_reference": "Missing"},
        format="json",
    )
    assert invalid.status_code == 400


def test_delivery_order_and_live_queue(manager_client, restaurant_units, product):
    unit, other = restaurant_units
    data = payload(unit, product, "delivery") | {"order_type": "DELIVERY"}
    assert manager_client.post(URL, data, format="json").status_code == 400
    data["table_reference"] = ""
    result = manager_client.post(URL, data, format="json")
    assert result.status_code == 201, result.data
    assert result.data["order_type"] == "DELIVERY"
    assert result.data["table"] is None
    served_order(manager_client, unit, product)
    assert (
        manager_client.post(URL, payload(other, product, "elsewhere"), format="json").status_code
        == 201
    )
    scope = {"business_unit": str(unit.pk), "live": "1", "status": "OPEN"}
    queue = manager_client.get(URL, scope).data
    assert queue["status_counts"] == {"OPEN": 1, "SERVED": 1}
    assert [row["id"] for row in queue["results"]] == [result.data["id"]]
    cancel = manager_client.post(
        f"{URL}{result.data['id']}/cancel/",
        {"reason": "Customer left", "revision": result.data["revision"]},
        format="json",
    )
    assert cancel.status_code == 200
    assert manager_client.get(URL, scope).data["status_counts"] == {"SERVED": 1}


def test_menu_section_filter_is_department_scoped(manager_client, restaurant_units, product):
    unit, other = restaurant_units
    RestaurantMenuEntry.objects.filter(business_unit=other).update(section="Other")
    params = {"business_unit": str(unit.pk), "branch": str(unit.branch_id), "include_sections": "1"}
    data = manager_client.get(f"{URL}menu/", params | {"section": "Other"}).data
    assert data["sections"] == ["Drinks"]
    assert data["results"] == []
    data = manager_client.get(f"{URL}menu/", params | {"section": "Drinks"}).data
    assert data["results"][0]["id"] == str(product.pk)
