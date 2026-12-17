"""Release gate: one hybrid branch, two departments and one reconciled cash shift."""

from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db.models import Sum
from django.utils import timezone
from rest_framework.test import APIClient

from modules.accounts.models import UserBranchAccess
from modules.branches.models import CashMovement, CashSession
from modules.organizations.models import BusinessUnit, Organization
from modules.payments.models import Payment
from modules.sales.models import RestaurantMenuEntry, RestaurantTable, Sale

pytestmark = pytest.mark.django_db

SESSIONS = "/api/v2/cash-sessions/"
SALES = "/api/v2/sales/"
ORDERS = "/api/v2/restaurant-orders/"
TABLES = "/api/v2/restaurant-tables/"


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def post(client, path, expected, **payload):
    response = client.post(path, payload, format="json")
    assert response.status_code == expected, response.data
    return response.data


def test_hybrid_cash_trading_day(
    organization, branch, till, cashier, supervisor, manager, make_user, make_product
):
    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    # Branch creation seeds a default retail department.
    retail = BusinessUnit.objects.get(
        organization=organization, branch=branch, code="retail",
    )
    restaurant, _ = BusinessUnit.objects.get_or_create(
        organization=organization, branch=branch, code="restaurant",
        defaults={"name": "Restaurant", "unit_type": BusinessUnit.UnitType.RESTAURANT},
    )
    first_table = RestaurantTable.objects.create(business_unit=restaurant, name="T1", capacity=4)
    second_table = RestaurantTable.objects.create(business_unit=restaurant, name="T2", capacity=4)
    milk = make_product(name="Milk", price="100.00", stock_level=50)
    tea = make_product(name="Tea", price="100.00", stock_level=50)
    cake = make_product(name="Cake", price="150.00", stock_level=50)
    for product in (tea, cake):
        RestaurantMenuEntry.objects.create(business_unit=restaurant, product=product)

    cook = make_user("acceptance-cook", role="KITCHEN_STAFF")
    waiter = make_user("acceptance-waiter", role="WAITER")
    for user in (cook, waiter):
        UserBranchAccess.objects.create(user=user, branch=branch)
    checkout = client_for(cashier)
    kitchen = client_for(cook)
    service = client_for(waiter)
    review = client_for(supervisor)
    management = client_for(manager)

    shift = post(checkout, SESSIONS + "open/", 201, till=str(till.pk), opening_cash="500.00")
    sale_payload = {
        "client_reference": "hybrid-retail-1",
        "business_unit": str(retail.pk),
        "till": str(till.pk),
        "payment_method": "CASH",
        "cash_received": "200.00",
        "items": [{"product": str(milk.pk), "quantity": 2}],
    }
    sale = post(checkout, SALES, 201, **sale_payload)
    assert sale["total_amount"] == "200.00"
    assert post(checkout, SALES, 200, **sale_payload)["id"] == sale["id"]
    receipt = checkout.get(f"{SALES}{sale['id']}/receipt/")
    assert receipt.status_code == 200
    assert sale["sale_number"] in receipt.content.decode()
    returned = post(
        checkout, f"{SALES}{sale['id']}/returns/", 200,
        reason="CUSTOMER_CHANGE", refund_method="CASH",
        lines=[{"sale_item": sale["items"][0]["id"], "quantity": 1, "restock": True}],
    )
    assert post(review, f"/api/v2/returns/{returned['id']}/complete/", 200)["status"] == "COMPLETED"
    post(review, f"/api/v2/returns/{returned['id']}/complete/", 200)
    milk.refresh_from_db()
    assert milk.stock_level == 49

    order = post(
        service, ORDERS, 201,
        branch=str(branch.pk), business_unit=str(restaurant.pk), table=str(first_table.pk),
        client_reference="hybrid-restaurant-1", order_type="DINE_IN",
        items=[{"product": str(tea.pk), "quantity": 1}],
    )
    order_url = f"{ORDERS}{order['id']}/"
    post(service, order_url + "send/", 200)
    line = order["items"][0]["id"]
    post(kitchen, order_url + f"items/{line}/ready/", 200)
    served = post(service, order_url + f"items/{line}/serve/", 200)
    assert served["status"] == "SERVED"
    moved = post(
        service, order_url + "transfer/", 200,
        table=str(second_table.pk), revision=served["revision"],
    )
    assert management.get(f"{TABLES}{first_table.pk}/").data["occupied"] is False
    assert management.get(f"{TABLES}{second_table.pk}/").data["occupied"] is True
    added = post(
        service, order_url + "add-items/", 201,
        client_reference="hybrid-second-round", revision=moved["revision"],
        expected_status="SERVED", items=[{"product": str(cake.pk), "quantity": 1}],
    )
    assert added["status"] == "SENT"
    new_line = next(item for item in added["items"] if item["preparation_status"] == "SENT")
    post(kitchen, order_url + f"items/{new_line['id']}/ready/", 200, revision=added["revision"])
    served = post(
        service, order_url + f"items/{new_line['id']}/serve/", 200, revision=added["revision"]
    )
    assert served["status"] == "SERVED"
    split = post(
        management, order_url + "split-bills/", 201, revision=served["revision"], mode="ITEMS",
        bills=[{"lines": [{"item": item["id"], "quantity": 1}]} for item in served["items"]],
    )
    assert len(split["billing"]["bills"]) == 2
    for index in range(2):
        bill = split["billing"]["bills"][index]
        bill_path = order_url + f"bills/{bill['id']}/checkout/"
        payload = {
            "revision": split["revision"], "payment_method": "CASH",
            "cash_received": bill["amount"], "till": str(till.pk),
        }
        split = post(checkout, bill_path, 201, **payload)
        paid_bill = split["billing"]["bills"][index]
        sale_id = paid_bill["billing"]["sale_id"]
        retry = post(checkout, bill_path, 200, **payload)
        assert retry["billing"]["bills"][index]["billing"]["sale_id"] == sale_id
        receipt = checkout.get(f"{SALES}{sale_id}/receipt/?output=thermal")
        assert receipt.status_code == 200
        assert management.get(f"{TABLES}{second_table.pk}/").data["occupied"] is (index == 0)

    assert split["billing"]["status"] == "PAID"
    assert Sale.objects.filter(business_unit=retail).count() == 1
    assert Sale.objects.filter(business_unit=restaurant).count() == 2
    assert Payment.objects.filter(status=Payment.Status.COMPLETED).aggregate(total=Sum("amount"))[
        "total"
    ] == Decimal("450.00")
    assert Payment.objects.filter(status=Payment.Status.REFUNDED).aggregate(total=Sum("amount"))[
        "total"
    ] == Decimal("100.00")
    tea.refresh_from_db()
    cake.refresh_from_db()
    assert tea.stock_level == cake.stock_level == 49
    session = CashSession.objects.get(pk=shift["id"])
    assert session.movements.filter(source=CashMovement.Source.SALE).count() == 3
    assert session.movements.filter(source=CashMovement.Source.REFUND).count() == 1
    closed = post(review, f"{SESSIONS}{session.pk}/close/", 200, counted_cash="850.00")
    assert closed["expected_cash"] == "850.00"
    assert closed["cash_variance"] == "0.00"
    params = {
        "branch": str(branch.pk),
        "date": timezone.localdate(timezone=ZoneInfo(organization.timezone)).isoformat(),
    }
    assert checkout.get(SESSIONS + "daily-closeout/", params).status_code == 403
    report = management.get(SESSIONS + "daily-closeout/", params)
    assert report.status_code == 200, report.data
    assert report.data["count"] == 1
    totals = report.data["totals"]
    assert Decimal(totals["cash_sales"]) == Decimal("450.00")
    assert Decimal(totals["cash_refunds"]) == Decimal("100.00")
    assert Decimal(totals["expected_cash"]) == Decimal("850.00")
    assert Decimal(totals["cash_variance"]) == 0

    finalized = post(
        management,
        SESSIONS + "z-report/",
        201,
        branch=str(branch.pk),
        date=params["date"],
    )
    assert finalized["snapshot"]["report_type"] == "Z"
    assert finalized["snapshot"]["sales"]["total"] == "450.00"
    assert finalized["snapshot"]["returns"]["total"] == "100.00"
    assert finalized["snapshot"]["cash"]["expected_closing"] == "850.00"
