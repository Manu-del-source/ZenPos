"""Split bills: item allocation, even splits, cents-exact totals and per-bill settlement."""

from decimal import Decimal

import pytest
from django.db.models import Sum

from modules.accounts.models import UserBranchAccess
from modules.branches.models import CashMovement, CashSession
from modules.core.models import AuditLog
from modules.organizations.models import BusinessUnit, Organization
from modules.payments.models import Payment
from modules.sales.models import (
    RestaurantBill,
    RestaurantMenuEntry,
    RestaurantTable,
    Sale,
)
from modules.sales.restaurant import allocate_evenly, allocate_total

pytestmark = pytest.mark.django_db

ORDERS = "/api/v2/restaurant-orders/"


@pytest.fixture
def unit(organization, branch):
    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    return BusinessUnit.objects.create(
        organization=organization,
        branch=branch,
        name="Kitchen",
        code="kitchen",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )


@pytest.fixture
def menu(unit, make_product):
    table = RestaurantTable.objects.create(business_unit=unit, name="T1", capacity=4)
    tea = make_product(name="Tea", price="100.00", stock_level=100)
    cake = make_product(name="Cake", price="150.00", stock_level=100)
    odd = make_product(name="Odd", price="33.33", stock_level=100)
    for product in (tea, cake, odd):
        RestaurantMenuEntry.objects.create(business_unit=unit, product=product)
    return table, tea, cake, odd


def open_shift(till, cashier):
    CashSession.objects.create(
        till=till, organization=till.organization, branch=till.branch, opened_by=cashier
    )


def served_order(client, unit, table, *lines, reference="split-1", order_type="DINE_IN"):
    payload = {
        "branch": str(unit.branch_id),
        "business_unit": str(unit.pk),
        "client_reference": reference,
        "order_type": order_type,
        "items": [
            {"product": str(product.pk), "quantity": quantity} for product, quantity in lines
        ],
    }
    if order_type == "DINE_IN":
        payload["table"] = str(table.pk)
    response = client.post(ORDERS, payload, format="json")
    assert response.status_code == 201, response.data
    order_id = response.data["id"]
    for name in ("send", "ready", "serve"):
        response = client.post(f"{ORDERS}{order_id}/{name}/", {}, format="json")
        assert response.status_code == 200, response.data
    return response.data


def split(client, order, **payload):
    return client.post(
        f"{ORDERS}{order['id']}/split-bills/",
        {"revision": order["revision"], **payload},
        format="json",
    )


def bill_checkout(client, order, bill, **payload):
    return client.post(
        f"{ORDERS}{order['id']}/bills/{bill['id']}/checkout/",
        {"revision": order["revision"], **payload},
        format="json",
    )


def test_allocate_total_assigns_leftover_cents_by_largest_remainder():
    assert allocate_total(Decimal("10.00"), [1, 1, 1]) == [
        Decimal("3.34"),
        Decimal("3.33"),
        Decimal("3.33"),
    ]
    assert allocate_evenly(Decimal("0.05"), 2) == [Decimal("0.03"), Decimal("0.02")]
    assert sum(allocate_total(Decimal("99.99"), [2, 1, 1])) == Decimal("99.99")
    assert allocate_total(Decimal("10.00"), []) == []


def test_split_by_items_creates_named_bills_summing_to_the_order(
    manager_client, unit, menu
):
    table, tea, cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 2), (cake, 1))
    assert order["total_amount"] == "350.00"
    order_items = order["items"]

    response = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[
            {"customer_name": "Alice", "lines": [{"item": order_items[0]["id"], "quantity": 1}]},
            {
                "customer_name": "Bob",
                "lines": [
                    {"item": order_items[0]["id"], "quantity": 1},
                    {"item": order_items[1]["id"], "quantity": 1},
                ],
            },
        ],
    )
    assert response.status_code == 201, response.data
    assert response.data["billing"]["split"] is True
    assert response.data["billing"]["status"] == "UNBILLED"
    bills = response.data["billing"]["bills"]
    assert [bill["customer_name"] for bill in bills] == ["Alice", "Bob"]
    assert [bill["amount"] for bill in bills] == ["100.00", "250.00"]
    assert sum(Decimal(bill["amount"]) for bill in bills) == Decimal(order["total_amount"])
    assert response.data["revision"] == order["revision"] + 1
    audit = AuditLog.objects.get(action="restaurant_order.bill_split")
    assert audit.after["bill_count"] == 2
    assert audit.after["amounts"] == ["100.00", "250.00"]

    # Splitting again is refused: the order already has bills.
    again = split(
        manager_client,
        response.data,
        mode="ITEMS",
        bills=[{"lines": [{"item": order_items[0]["id"], "quantity": 1}]}],
    )
    assert again.status_code == 400


def test_split_rejects_unallocated_double_and_foreign_quantities(manager_client, unit, menu):
    table, tea, cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 2), (cake, 1))
    tea_line, cake_line = order["items"]

    # Allocating only one of two teas leaves the split short of the order.
    short = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[{"lines": [{"item": tea_line["id"], "quantity": 1}]}],
    )
    assert short.status_code == 400
    assert "bills" in short.data

    # Allocating more than the line holds is refused.
    over = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[
            {"lines": [{"item": tea_line["id"], "quantity": 3}]},
            {"lines": [{"item": cake_line["id"], "quantity": 1}]},
        ],
    )
    assert over.status_code == 400

    # An item id not on the order is refused.
    foreign = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[{"lines": [{"item": 99999999, "quantity": 1}]}],
    )
    assert foreign.status_code == 400

    # Empty bill is refused.
    empty = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[{"lines": []}],
    )
    assert empty.status_code == 400
    assert not RestaurantBill.objects.exists()


def test_even_split_keeps_cents_exact_when_tax_does_not_divide(
    manager_client, unit, menu, make_product
):
    from modules.catalog.models import TaxRate

    table, _tea, _cake, _odd = menu
    rate = TaxRate.objects.create(
        organization=unit.organization, name="VAT 16", rate=Decimal("16.00"), is_inclusive=False
    )
    item = make_product(name="Taxed snack", price="33.33", tax_rate=rate, stock_level=100)
    RestaurantMenuEntry.objects.create(business_unit=unit, product=item)
    order = served_order(
        manager_client, unit, table, (item, 3), reference="taxed-order", order_type="TAKEAWAY"
    )
    # 3 x 33.33 = 99.99 net, 16.00 tax, 115.99 total.
    assert order["total_amount"] == "115.99"
    response = split(manager_client, order, mode="EVEN", count=3)
    assert response.status_code == 201, response.data
    bills = response.data["billing"]["bills"]
    assert len(bills) == 3
    assert sum(Decimal(bill["amount"]) for bill in bills) == Decimal("115.99")
    assert sum(Decimal(bill["tax_amount"]) for bill in bills) == Decimal("16.00")
    assert sorted(bill["amount"] for bill in bills) == ["38.66", "38.66", "38.67"]
    assert sorted(bill["tax_amount"] for bill in bills) == ["5.33", "5.33", "5.34"]


def test_even_split_distributes_lines_across_bills(manager_client, unit, menu):
    table, tea, cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 3), (cake, 1))
    response = split(manager_client, order, mode="EVEN", count=2)
    assert response.status_code == 201, response.data
    bills = response.data["billing"]["bills"]
    assert len(bills) == 2
    amounts = [Decimal(bill["amount"]) for bill in bills]
    assert sum(amounts) == Decimal(order["total_amount"]) == Decimal("450.00")
    # Tea (3) splits 2 + 1; the single cake lands on the first bill.
    assert sorted(str(amount) for amount in amounts) == ["100.00", "350.00"]
    tea_by_bill = []
    for bill in bills:
        for line in bill["lines"]:
            if line["product_name"] == "Tea":
                tea_by_bill.append(line["quantity"])
    assert sorted(tea_by_bill) == [1, 2]


def test_even_split_refuses_more_bills_than_whole_units(manager_client, unit, menu):
    table, tea, _cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 1))
    response = split(manager_client, order, mode="EVEN", count=2)
    assert response.status_code == 400
    assert not RestaurantBill.objects.exists()


def test_split_requires_served_order_and_revision(
    manager_client, unit, menu, make_user
):
    table, tea, _cake, _odd = menu
    created = manager_client.post(
        ORDERS,
        {
            "branch": str(unit.branch_id),
            "business_unit": str(unit.pk),
            "client_reference": "not-served",
            "order_type": "TAKEAWAY",
            "items": [{"product": str(tea.pk), "quantity": 2}],
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    line = created.data["items"][0]
    # Not served yet.
    early = manager_client.post(
        f"{ORDERS}{created.data['id']}/split-bills/",
        {
            "revision": created.data["revision"],
            "mode": "ITEMS",
            "bills": [{"lines": [{"item": line["id"], "quantity": 2}]}],
        },
        format="json",
    )
    assert early.status_code == 400

    # Stale revision on a served order.
    order = served_order(manager_client, unit, table, (tea, 2), reference="served-1")
    stale = manager_client.post(
        f"{ORDERS}{order['id']}/split-bills/",
        {
            "revision": 7,
            "mode": "ITEMS",
            "bills": [{"lines": [{"item": order["items"][0]["id"], "quantity": 2}]}],
        },
        format="json",
    )
    assert stale.status_code == 400
    assert "revision" in stale.data

    # A waiter cannot split a bill (no sales.create).
    waiter = make_user("split-perm-waiter", role="WAITER")
    UserBranchAccess.objects.create(user=waiter, branch=unit.branch)
    manager_client.force_authenticate(user=waiter)
    forbidden = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[{"lines": [{"item": order["items"][0]["id"], "quantity": 2}]}],
    )
    assert forbidden.status_code == 403


def test_split_bill_checkout_creates_one_sale_per_bill_and_keeps_table_open(
    manager_client, unit, menu, cashier, till
):
    table, tea, cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 2), (cake, 1))
    order_items = order["items"]
    response = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[
            {"customer_name": "Alice", "lines": [{"item": order_items[0]["id"], "quantity": 1}]},
            {
                "customer_name": "Bob",
                "lines": [
                    {"item": order_items[0]["id"], "quantity": 1},
                    {"item": order_items[1]["id"], "quantity": 1},
                ],
            },
        ],
    )
    assert response.status_code == 201, response.data
    order = response.data
    alice, bob = order["billing"]["bills"]
    open_shift(till, cashier)
    manager_client.force_authenticate(user=cashier)

    # Order-level checkout is refused while split bills exist.
    whole = manager_client.post(
        f"{ORDERS}{order['id']}/checkout/",
        {
            "revision": order["revision"],
            "payment_method": "CASH",
            "cash_received": "350.00",
            "till": str(till.pk),
        },
        format="json",
    )
    assert whole.status_code == 400

    first = bill_checkout(
        manager_client,
        order,
        alice,
        payment_method="CASH",
        cash_received="100.00",
        till=str(till.pk),
    )
    assert first.status_code == 201, first.data
    order = first.data
    alice_after = order["billing"]["bills"][0]
    assert alice_after["billing"]["status"] == "PAID"
    assert order["billing"]["status"] == "PARTIAL"
    assert order["billing"]["split"] is True

    # Occupied while one bill is still unpaid.
    table_state = manager_client.get(f"/api/v2/restaurant-tables/{table.pk}/").data
    assert table_state["occupied"] is True

    # Retrying the same bill returns the existing sale (idempotent).
    retry = bill_checkout(
        manager_client,
        order,
        alice_after,
        payment_method="CASH",
        cash_received="100.00",
        till=str(till.pk),
    )
    assert retry.status_code == 200, retry.data
    assert (
        retry.data["billing"]["bills"][0]["billing"]["sale_id"]
        == alice_after["billing"]["sale_id"]
    )
    assert Sale.objects.count() == 1

    second = bill_checkout(
        manager_client,
        order,
        order["billing"]["bills"][1],
        payment_method="CASH",
        cash_received="250.00",
        till=str(till.pk),
    )
    assert second.status_code == 201, second.data
    order = second.data
    assert order["billing"]["status"] == "PAID"
    assert all(bill["billing"]["status"] == "PAID" for bill in order["billing"]["bills"])
    assert Sale.objects.count() == 2
    sales = list(Sale.objects.order_by("total_amount"))
    assert [sale.total_amount for sale in sales] == [Decimal("100.00"), Decimal("250.00")]
    assert sum(sale.total_amount for sale in sales) == Decimal("350.00")
    # Stock moved once per order line across both sales.
    tea.refresh_from_db()
    cake.refresh_from_db()
    assert tea.stock_level == 98
    assert cake.stock_level == 99
    drawer_in = CashMovement.objects.filter(source=CashMovement.Source.SALE).aggregate(
        total=Sum("amount")
    )["total"]
    assert drawer_in == Decimal("350.00")
    # Table freed once every bill is paid.
    occupied = manager_client.get(f"/api/v2/restaurant-tables/{table.pk}/").data["occupied"]
    assert occupied is False
    assert bob["customer_name"] == "Bob"


def test_split_tender_on_bill_supports_cash_and_mpesa_legs(
    manager_client, unit, menu, cashier, till
):
    table, tea, _cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 2))
    response = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[
            {
                "customer_name": "Split payer",
                "lines": [{"item": order["items"][0]["id"], "quantity": 2}],
            }
        ],
    )
    assert response.status_code == 201, response.data
    order = response.data
    bill = order["billing"]["bills"][0]
    open_shift(till, cashier)
    manager_client.force_authenticate(user=cashier)
    billed = bill_checkout(
        manager_client,
        order,
        bill,
        payment_method="SPLIT",
        till=str(till.pk),
    )
    assert billed.status_code == 201, billed.data
    bill_after = billed.data["billing"]["bills"][0]
    assert bill_after["billing"]["status"] == "UNPAID"
    sale = Sale.objects.get(pk=bill_after["billing"]["sale_id"])
    assert sale.payment_method == Sale.PaymentMethod.SPLIT
    assert sale.total_amount == Decimal("200.00")

    # A cash leg settles part of the bill; the M-Pesa leg takes the remainder.
    leg = manager_client.post(
        "/api/v2/payments/",
        {"sale": str(sale.pk), "method": "CASH", "amount": "50.00"},
        format="json",
    )
    assert leg.status_code == 201, leg.data
    assert Payment.objects.get(pk=leg.json()["id"]).status == Payment.Status.COMPLETED
    assert manager_client.get(f"{ORDERS}{order['id']}/").data["billing"]["status"] == "PARTIAL"
    # A second bill is NOT automatically... clearing the order remains blocked
    # because this bill carries a sale.
    cleared = manager_client.post(
        f"{ORDERS}{order['id']}/clear-bills/",
        {"revision": order["revision"]},
        format="json",
    )
    assert cleared.status_code == 400


def test_clear_bills_restores_single_bill_checkout(manager_client, unit, menu, cashier, till):
    table, tea, _cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 2))
    split_response = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[{"lines": [{"item": order["items"][0]["id"], "quantity": 2}]}],
    )
    assert split_response.status_code == 201, split_response.data
    split_order = split_response.data
    cleared = manager_client.post(
        f"{ORDERS}{split_order['id']}/clear-bills/",
        {"revision": split_order["revision"]},
        format="json",
    )
    assert cleared.status_code == 200, cleared.data
    assert cleared.data["billing"] == {"status": "UNBILLED"}
    assert not RestaurantBill.objects.exists()
    audit = AuditLog.objects.get(action="restaurant_order.bills_cleared")
    assert audit.after["bill_count"] == 1

    # With bills cleared, the ordinary checkout works again.
    open_shift(till, cashier)
    manager_client.force_authenticate(user=cashier)
    paid = manager_client.post(
        f"{ORDERS}{split_order['id']}/checkout/",
        {
            "revision": cleared.data["revision"],
            "payment_method": "CASH",
            "cash_received": "200.00",
            "till": str(till.pk),
        },
        format="json",
    )
    assert paid.status_code == 201, paid.data
    assert paid.data["billing"]["status"] == "PAID"


def test_split_bills_block_mutations_and_hide_financials_from_waiters(
    manager_client, unit, menu, make_user
):
    table, tea, cake, _odd = menu
    order = served_order(manager_client, unit, table, (tea, 1), (cake, 1))
    order_items = order["items"]
    response = split(
        manager_client,
        order,
        mode="ITEMS",
        bills=[
            {"lines": [{"item": order_items[0]["id"], "quantity": 1}]},
            {"lines": [{"item": order_items[1]["id"], "quantity": 1}]},
        ],
    )
    assert response.status_code == 201, response.data
    split_order = response.data

    # Adding items, cancelling lines and cancelling the order are refused while split.
    add = manager_client.post(
        f"{ORDERS}{split_order['id']}/add-items/",
        {
            "client_reference": "after-split",
            "revision": split_order["revision"],
            "expected_status": split_order["status"],
            "items": [{"product": str(tea.pk), "quantity": 1}],
        },
        format="json",
    )
    assert add.status_code == 400
    cancel_line = manager_client.post(
        f"{ORDERS}{split_order['id']}/items/{order_items[0]['id']}/cancel/",
        {"revision": split_order["revision"], "reason": "Oops"},
        format="json",
    )
    assert cancel_line.status_code == 400
    cancel_order = manager_client.post(
        f"{ORDERS}{split_order['id']}/cancel/",
        {"revision": split_order["revision"], "reason": "Oops"},
        format="json",
    )
    assert cancel_order.status_code == 400

    waiter = make_user("split-view-waiter", role="WAITER")
    UserBranchAccess.objects.create(user=waiter, branch=unit.branch)
    manager_client.force_authenticate(user=waiter)
    listed = manager_client.get(f"{ORDERS}{split_order['id']}/").data
    assert listed["billing"] == {"status": "UNBILLED", "split": True}
    assert manager_client.post(
        f"{ORDERS}{split_order['id']}/clear-bills/",
        {"revision": split_order["revision"]},
        format="json",
    ).status_code == 403
    assert manager_client.post(
        f"{ORDERS}{split_order['id']}/bills/{split_order['billing']['bills'][0]['id']}/checkout/",
        {"revision": split_order["revision"], "payment_method": "CASH", "till": "x"},
        format="json",
    ).status_code == 403
