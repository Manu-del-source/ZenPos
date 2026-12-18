"""Split-bill database invariants, checker output, and concurrent requests."""

import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from modules.organizations.models import BusinessUnit, Organization
from modules.sales.models import (
    RestaurantBill,
    RestaurantBillItem,
    RestaurantMenuEntry,
    RestaurantOrder,
    RestaurantOrderItem,
    RestaurantTable,
)
from modules.sales.restaurant_bills import build_split_bills

pytestmark = pytest.mark.django_db(transaction=True)

ORDERS_URL = "/api/v2/restaurant-orders/"


@pytest.fixture
def restaurant_context(organization, branch, make_product):
    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    unit = BusinessUnit.objects.create(
        organization=organization,
        branch=branch,
        name="Integrity Kitchen",
        code="integrity-kitchen",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )
    table = RestaurantTable.objects.create(business_unit=unit, name="T-INT", capacity=4)
    product = make_product(name="Integrity item", price="33.33", stock_level=100)
    RestaurantMenuEntry.objects.create(business_unit=unit, product=product)
    return {"unit": unit, "table": table, "product": product}


def create_order_and_split(*, manager, unit, product, quantity=3, count=3):
    subtotal = Decimal("33.33") * quantity
    tax = Decimal("16.00") if quantity == 3 else Decimal("0.00")
    with transaction.atomic():
        order = RestaurantOrder.objects.create(
            organization=unit.organization,
            branch=unit.branch,
            business_unit=unit,
            order_number=f"R-INTEGRITY-{uuid4().hex[:20]}",
            order_type=RestaurantOrder.OrderType.TAKEAWAY,
            status=RestaurantOrder.Status.SERVED,
            created_by=manager,
            served_at=timezone.now(),
            subtotal_amount=subtotal,
            tax_amount=tax,
            total_amount=subtotal + tax,
        )
        item = RestaurantOrderItem.objects.create(
            order=order,
            product=product,
            preparation_status=RestaurantOrder.Status.SERVED,
            quantity=quantity,
            unit_price=Decimal("33.33"),
            subtotal=subtotal,
            tax_amount=tax,
        )
        bills = build_split_bills(
            order,
            mode="EVEN",
            count=count,
            actor=manager,
        )
    return order, item, bills


def check_report(command="check_split_bill_integrity", *arguments, expect_failure=False):
    output = io.StringIO()
    if expect_failure:
        with pytest.raises(SystemExit) as exc:
            call_command(command, *arguments, "--format=json", stdout=output)
        assert exc.value.code == 1
    else:
        call_command(command, *arguments, "--format=json", stdout=output)
    return json.loads(output.getvalue())


def test_cent_exact_split_passes_the_read_only_checker(manager, restaurant_context):
    order, _item, bills = create_order_and_split(
        manager=manager,
        unit=restaurant_context["unit"],
        product=restaurant_context["product"],
    )

    report = check_report()

    assert report["status"] == "PASSED"
    assert report["checked"]["split_orders"] == 1
    assert report["checked"]["restaurant_bills"] == 3
    assert sum((bill.amount for bill in bills), Decimal("0.00")) == Decimal("115.99")
    assert [bill.tax_amount for bill in bills] == [
        Decimal("5.34"),
        Decimal("5.33"),
        Decimal("5.33"),
    ]
    assert RestaurantOrder.objects.filter(pk=order.pk).exists()


def test_database_rejects_cross_order_and_excess_allocations(manager, restaurant_context):
    order, item, bills = create_order_and_split(
        manager=manager,
        unit=restaurant_context["unit"],
        product=restaurant_context["product"],
    )
    other_order, foreign_item, _ = create_order_and_split(
        manager=manager,
        unit=restaurant_context["unit"],
        product=restaurant_context["product"],
        quantity=2,
        count=2,
    )

    with pytest.raises(IntegrityError) as cross_order_error:
        with transaction.atomic():
            RestaurantBillItem.objects.create(
                bill=bills[0],
                order_item=foreign_item,
                quantity=1,
                subtotal=Decimal("33.33"),
                tax_amount=Decimal("0.00"),
                amount=Decimal("33.33"),
            )
    assert cross_order_error.value.__cause__.sqlstate == "23514"
    assert "same order" in cross_order_error.value.__cause__.diag.message_primary

    with pytest.raises(IntegrityError) as excess_error:
        with transaction.atomic():
            RestaurantBillItem.objects.create(
                bill=bills[0],
                order_item=item,
                quantity=1,
                subtotal=Decimal("33.33"),
                tax_amount=Decimal("0.00"),
                amount=Decimal("33.33"),
            )
    assert excess_error.value.__cause__.sqlstate == "23514"
    assert "allocations exceed" in excess_error.value.__cause__.diag.message_primary

    assert RestaurantBillItem.objects.filter(bill__order=order).count() == 3
    assert RestaurantOrder.objects.filter(pk=other_order.pk).exists()


def test_database_rejects_non_largest_remainder_cent_reallocation(manager, restaurant_context):
    _order, item, bills = create_order_and_split(
        manager=manager,
        unit=restaurant_context["unit"],
        product=restaurant_context["product"],
    )

    with pytest.raises(IntegrityError) as allocation_error:
        with transaction.atomic():
            first_bill, second_bill = bills[:2]
            first_line = RestaurantBillItem.objects.get(bill=first_bill, order_item=item)
            first_line.subtotal += Decimal("0.01")
            first_line.amount += Decimal("0.01")
            first_line.save(update_fields=["subtotal", "amount"])
            first_bill.subtotal += Decimal("0.01")
            first_bill.amount += Decimal("0.01")
            first_bill.save(update_fields=["subtotal", "amount", "updated_at"])

            second_line = RestaurantBillItem.objects.get(bill=second_bill, order_item=item)
            second_line.subtotal -= Decimal("0.01")
            second_line.amount -= Decimal("0.01")
            second_line.save(update_fields=["subtotal", "amount"])
            second_bill.subtotal -= Decimal("0.01")
            second_bill.amount -= Decimal("0.01")
            second_bill.save(update_fields=["subtotal", "amount", "updated_at"])

    assert allocation_error.value.__cause__.sqlstate == "23514"
    assert (
        "cent-exact source-item allocation"
        in allocation_error.value.__cause__.diag.message_primary
    )
    assert RestaurantOrderItem.objects.filter(pk=item.pk).exists()


def test_duplicate_allocation_is_rejected_by_unique_constraint(manager, restaurant_context):
    unit = restaurant_context["unit"]
    product = restaurant_context["product"]
    with transaction.atomic():
        order = RestaurantOrder.objects.create(
            organization=unit.organization,
            branch=unit.branch,
            business_unit=unit,
            order_number=f"R-INTEGRITY-{uuid4().hex[:20]}",
            order_type=RestaurantOrder.OrderType.TAKEAWAY,
            status=RestaurantOrder.Status.SERVED,
            created_by=manager,
            served_at=timezone.now(),
            subtotal_amount=Decimal("99.99"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("99.99"),
        )
        item = RestaurantOrderItem.objects.create(
            order=order,
            product=product,
            preparation_status=RestaurantOrder.Status.SERVED,
            quantity=3,
            unit_price=Decimal("33.33"),
            subtotal=Decimal("99.99"),
            tax_amount=Decimal("0.00"),
        )
        bills = [
            RestaurantBill.objects.create(
                order=order,
                position=position,
                subtotal=Decimal("33.33"),
                tax_amount=Decimal("0.00"),
                amount=Decimal("33.33"),
                created_by=manager,
            )
            for position in range(1, 4)
        ]
        for bill in bills[:2]:
            RestaurantBillItem.objects.create(
                bill=bill,
                order_item=item,
                quantity=1,
                subtotal=Decimal("33.33"),
                tax_amount=Decimal("0.00"),
                amount=Decimal("33.33"),
            )

        with pytest.raises(IntegrityError):
            with transaction.atomic():
                RestaurantBillItem.objects.create(
                    bill=bills[0],
                    order_item=item,
                    quantity=1,
                    subtotal=Decimal("33.33"),
                    tax_amount=Decimal("0.00"),
                    amount=Decimal("33.33"),
                )

        RestaurantBillItem.objects.create(
            bill=bills[2],
            order_item=item,
            quantity=1,
            subtotal=Decimal("33.33"),
            tax_amount=Decimal("0.00"),
            amount=Decimal("33.33"),
        )

    assert RestaurantBillItem.objects.filter(bill__order=order, order_item=item).count() == 3


def test_deferred_database_check_rejects_underallocation(manager, restaurant_context):
    unit = restaurant_context["unit"]
    product = restaurant_context["product"]
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            order = RestaurantOrder.objects.create(
                organization=unit.organization,
                branch=unit.branch,
                business_unit=unit,
                order_number="R-INTEGRITY-UNDERALLOCATED",
                order_type=RestaurantOrder.OrderType.TAKEAWAY,
                status=RestaurantOrder.Status.SERVED,
                created_by=manager,
                served_at=timezone.now(),
                subtotal_amount=Decimal("99.99"),
                tax_amount=Decimal("0.00"),
                total_amount=Decimal("99.99"),
            )
            item = RestaurantOrderItem.objects.create(
                order=order,
                product=product,
                preparation_status=RestaurantOrder.Status.SERVED,
                quantity=3,
                unit_price=Decimal("33.33"),
                subtotal=Decimal("99.99"),
                tax_amount=Decimal("0.00"),
            )
            bill = RestaurantBill.objects.create(
                order=order,
                position=1,
                subtotal=Decimal("66.66"),
                tax_amount=Decimal("0.00"),
                amount=Decimal("66.66"),
                created_by=manager,
            )
            RestaurantBillItem.objects.create(
                bill=bill,
                order_item=item,
                quantity=2,
                subtotal=Decimal("66.66"),
                tax_amount=Decimal("0.00"),
                amount=Decimal("66.66"),
            )

    assert not RestaurantOrder.objects.filter(order_number="R-INTEGRITY-UNDERALLOCATED").exists()


def test_checker_reports_excess_allocation_after_privileged_trigger_bypass(
    manager, restaurant_context
):
    order, _item, bills = create_order_and_split(
        manager=manager,
        unit=restaurant_context["unit"],
        product=restaurant_context["product"],
    )
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE sales_restaurantbillitem DISABLE TRIGGER USER")
    try:
        RestaurantBillItem.objects.filter(bill=bills[0]).update(quantity=2)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE sales_restaurantbillitem ENABLE TRIGGER USER")

    report = check_report(expect_failure=True)
    codes = {issue["code"] for issue in report["issues"]}

    assert report["status"] == "FAILED"
    assert "split_order_item_overallocated" in codes
    assert report["scope"]["organization"] is None
    assert RestaurantOrder.objects.filter(pk=order.pk).exists()


def test_checker_reports_cross_order_reference_after_privileged_trigger_bypass(
    manager, restaurant_context
):
    order, _item, bills = create_order_and_split(
        manager=manager,
        unit=restaurant_context["unit"],
        product=restaurant_context["product"],
    )
    _foreign_order, foreign_item, _foreign_bills = create_order_and_split(
        manager=manager,
        unit=restaurant_context["unit"],
        product=restaurant_context["product"],
        quantity=2,
        count=2,
    )
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE sales_restaurantbillitem DISABLE TRIGGER USER")
    try:
        RestaurantBillItem.objects.create(
            bill=bills[0],
            order_item=foreign_item,
            quantity=1,
            subtotal=Decimal("33.33"),
            tax_amount=Decimal("0.00"),
            amount=Decimal("33.33"),
        )
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE sales_restaurantbillitem ENABLE TRIGGER USER")

    report = check_report(expect_failure=True)
    codes = {issue["code"] for issue in report["issues"]}

    assert "cross_order_bill_item_reference" in codes
    assert RestaurantOrder.objects.filter(pk=order.pk).exists()


def test_concurrent_split_requests_serialize_on_order_revision(manager, restaurant_context):
    unit = restaurant_context["unit"]
    product = restaurant_context["product"]
    client = APIClient()
    client.force_authenticate(user=manager)
    created = client.post(
        ORDERS_URL,
        {
            "branch": str(unit.branch_id),
            "business_unit": str(unit.pk),
            "client_reference": "parallel-split-order",
            "order_type": "TAKEAWAY",
            "items": [{"product": str(product.pk), "quantity": 2}],
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    order = created.data
    for action in ("send", "ready", "serve"):
        response = client.post(f"{ORDERS_URL}{order['id']}/{action}/", {}, format="json")
        assert response.status_code == 200, response.data
        order = response.data
    item_id = order["items"][0]["id"]
    payload = {
        "revision": order["revision"],
        "mode": "ITEMS",
        "bills": [
            {"lines": [{"item": item_id, "quantity": 1}]},
            {"lines": [{"item": item_id, "quantity": 1}]},
        ],
    }
    barrier = threading.Barrier(2)

    def submit_split():
        close_old_connections()
        try:
            thread_client = APIClient()
            thread_client.force_authenticate(user=manager)
            barrier.wait(timeout=10)
            response = thread_client.post(
                f"{ORDERS_URL}{order['id']}/split-bills/", payload, format="json"
            )
            return response.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit_split) for _ in range(2)]
        statuses = sorted(future.result(timeout=30) for future in futures)

    assert statuses == [201, 400]
    split_order = RestaurantOrder.objects.get(pk=order["id"])
    assert split_order.bills.count() == 2
    assert sum(
        RestaurantBillItem.objects.filter(bill__order=split_order).values_list(
            "quantity", flat=True
        )
    ) == 2
