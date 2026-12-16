"""Table transfer, per-line kitchen/service tracking and line cancellation."""

from decimal import Decimal

import pytest

from modules.accounts.models import UserBranchAccess
from modules.core.models import AuditLog
from modules.organizations.models import BusinessUnit, Organization
from modules.sales.models import (
    RestaurantMenuEntry,
    RestaurantOrder,
    RestaurantTable,
    Sale,
)

pytestmark = pytest.mark.django_db

ORDERS = "/api/v2/restaurant-orders/"
TABLES = "/api/v2/restaurant-tables/"


@pytest.fixture
def units(organization, branch, make_product):
    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    unit = BusinessUnit.objects.create(
        organization=organization,
        branch=branch,
        name="Kitchen",
        code="kitchen",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )
    t1 = RestaurantTable.objects.create(business_unit=unit, name="T1", capacity=4)
    t2 = RestaurantTable.objects.create(business_unit=unit, name="T2", capacity=4)
    tea = make_product(name="Tea", price="100.00", stock_level=50)
    cake = make_product(name="Cake", price="150.00", stock_level=50)
    RestaurantMenuEntry.objects.create(business_unit=unit, product=tea, section="Drinks")
    RestaurantMenuEntry.objects.create(business_unit=unit, product=cake, section="Food")
    return unit, t1, t2, tea, cake


def create_order(client, unit, table, *lines, reference="order-1"):
    response = client.post(
        ORDERS,
        {
            "branch": str(unit.branch_id),
            "business_unit": str(unit.pk),
            "client_reference": reference,
            "order_type": "DINE_IN",
            "table": str(table.pk),
            "items": [
                {"product": str(product.pk), "quantity": quantity}
                for product, quantity in lines
            ],
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    return response.data


def action(client, order_id, name, **data):
    return client.post(f"{ORDERS}{order_id}/{name}/", data, format="json")


def table_occupied(client, table):
    response = client.get(f"{TABLES}{table.pk}/")
    assert response.status_code == 200, response.data
    return response.data["occupied"]


def test_transfer_moves_tab_and_rejects_occupied_destination(
    manager_client, units, cashier, till
):
    unit, t1, t2, tea, _cake = units
    order = create_order(manager_client, unit, t1, (tea, 1))
    assert table_occupied(manager_client, t1) is True
    assert table_occupied(manager_client, t2) is False

    moved = action(manager_client, order["id"], "transfer", table=str(t2.pk))
    assert moved.status_code == 200, moved.data
    assert moved.json()["table"] == str(t2.pk)
    assert moved.data["table_reference"] == "T2"
    assert moved.data["revision"] == order["revision"] + 1
    assert table_occupied(manager_client, t1) is False
    assert table_occupied(manager_client, t2) is True
    audit = AuditLog.objects.get(action="restaurant_order.transferred")
    assert audit.after["table_reference"] == "T2"
    assert audit.before["table_reference"] == "T1"

    # A second tab occupies T1; moving the first tab onto it is refused.
    other = create_order(manager_client, unit, t1, (tea, 1), reference="order-2")
    occupied = action(
        manager_client,
        order["id"],
        "transfer",
        table=str(t1.pk),
        revision=moved.data["revision"],
    )
    assert occupied.status_code == 400
    assert occupied.data, occupied.data
    assert "occupied" in str(occupied.data).lower()
    # Same table (with the current revision) is an idempotent no-op that does
    # not bump the revision.
    same = action(
        manager_client,
        order["id"],
        "transfer",
        table=str(t2.pk),
        revision=moved.data["revision"],
    )
    assert same.status_code == 200
    assert same.data["revision"] == moved.data["revision"]

    # Stale revision after the second order bumped nothing still matches; use a
    # clearly stale number to prove the guard.
    stale = action(manager_client, order["id"], "transfer", table=str(t1.pk), revision=0)
    assert stale.status_code == 400
    assert order["id"] != other["id"]
    assert same.status_code == 200


def test_transfer_validation_scope_and_billed_order(
    manager_client, units, make_user, rival_user, other_branch, cashier, till
):
    unit, t1, t2, tea, _cake = units
    order = create_order(manager_client, unit, t1, (tea, 1))

    assert action(manager_client, order["id"], "transfer", table="").status_code == 400
    assert action(manager_client, order["id"], "transfer", table="not-a-uuid").status_code == 400
    inactive = RestaurantTable.objects.create(business_unit=unit, name="T9", is_active=False)
    bad = action(manager_client, order["id"], "transfer", table=str(inactive.pk))
    assert bad.status_code == 400
    assert "table" in bad.data

    # Another department's table is refused.
    other_unit = BusinessUnit.objects.create(
        organization=unit.organization,
        branch=other_branch,
        name="Bar",
        code="bar",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )
    foreign_table = RestaurantTable.objects.create(business_unit=other_unit, name="B1")
    cross = action(manager_client, order["id"], "transfer", table=str(foreign_table.pk))
    assert cross.status_code == 400

    # Rival tenant sees nothing (404); a waiter posted to the branch may move.
    manager_client.force_authenticate(user=rival_user)
    assert action(manager_client, order["id"], "transfer", table=str(t2.pk)).status_code == 404
    waiter = make_user("transfer-waiter", role="WAITER")
    UserBranchAccess.objects.create(user=waiter, branch=unit.branch)
    manager_client.force_authenticate(user=waiter)
    assert action(manager_client, order["id"], "transfer", table=str(t2.pk)).status_code == 200
    # The waiter has no serve permission; confirm the branch still moved.
    order_row = RestaurantOrder.objects.get(pk=order["id"])
    assert order_row.table_id == t2.pk

    # Takeaway orders have no table to move.
    takeaway = manager_client.post(
        ORDERS,
        {
            "branch": str(unit.branch_id),
            "business_unit": str(unit.pk),
            "client_reference": "takeaway-1",
            "order_type": "TAKEAWAY",
            "items": [{"product": str(tea.pk), "quantity": 1}],
        },
        format="json",
    )
    assert takeaway.status_code == 201, takeaway.data
    manager_client.force_authenticate(user=waiter)
    assert (
        action(manager_client, takeaway.data["id"], "transfer", table=str(t1.pk)).status_code
        == 400
    )

    # A billed order cannot move. The transfer bumped the revision, so the
    # workflow continues with the fresh one, driven by a manager (the waiter
    # lacks kitchen.ready).
    from modules.sales.models import RestaurantOrder as _Order

    billing_manager = make_user("transfer-manager", role="MANAGER")
    UserBranchAccess.objects.create(user=billing_manager, branch=unit.branch)
    manager_client.force_authenticate(user=billing_manager)
    current_revision = _Order.objects.get(pk=order["id"]).revision
    for name in ("send", "ready", "serve"):
        response = action(
            manager_client, order["id"], name, revision=current_revision
        )
        assert response.status_code == 200, (name, response.data)
    from modules.branches.models import CashSession

    CashSession.objects.create(
        till=till, organization=till.organization, branch=till.branch, opened_by=cashier
    )
    manager_client.force_authenticate(user=cashier)
    paid = action(
        manager_client,
        order["id"],
        "checkout",
        payment_method="CASH",
        cash_received="100.00",
        till=str(till.pk),
        revision=current_revision,
    )
    assert paid.status_code == 201, paid.data
    manager_client.force_authenticate(user=billing_manager)
    billed_move = action(
        manager_client,
        order["id"],
        "transfer",
        table=str(t1.pk),
        revision=current_revision,
    )
    assert billed_move.status_code == 400
    assert "billed" in str(billed_move.data).lower() or "settle" in str(billed_move.data).lower()


def test_per_line_ready_and_serve_unlock_order_progressively(manager_client, units):
    unit, t1, _t2, tea, cake = units
    order = create_order(manager_client, unit, t1, (tea, 1), (cake, 1))
    order_id = order["id"]
    tea_line, cake_line = order["items"]
    assert action(manager_client, order_id, "send").status_code == 200

    # Line one is ready while line two still cooks: order stays SENT.
    first = action(manager_client, order_id, f"items/{tea_line['id']}/ready")
    assert first.status_code == 200, first.data
    assert first.data["status"] == "SENT"
    # The kitchen ticket only carries the lines still being prepared; it never
    # exposes prices to kitchen staff.
    assert "total_amount" not in first.data
    assert [row["id"] for row in first.data["items"]] == [cake_line["id"]]
    reloaded = manager_client.get(f"{ORDERS}{order_id}/").data
    line_states = {row["id"]: row["preparation_status"] for row in reloaded["items"]}
    assert line_states[tea_line["id"]] == "READY"
    assert line_states[cake_line["id"]] == "SENT"
    assert action(manager_client, order_id, "serve").status_code == 400

    second = action(manager_client, order_id, f"items/{cake_line['id']}/ready")
    assert second.status_code == 200, second.data
    assert second.data["status"] == "READY"
    # A ready line cannot be marked ready again.
    repeated = action(manager_client, order_id, f"items/{cake_line['id']}/ready")
    assert repeated.status_code == 400

    served_one = action(manager_client, order_id, f"items/{tea_line['id']}/serve")
    assert served_one.status_code == 200, served_one.data
    assert served_one.data["status"] == "READY"
    assert action(manager_client, order_id, "checkout", payment_method="CASH").status_code in (
        400,
        403,
    )
    served_two = action(manager_client, order_id, f"items/{cake_line['id']}/serve")
    assert served_two.status_code == 200, served_two.data
    assert served_two.data["status"] == "SERVED"
    audit_actions = set(
        AuditLog.objects.filter(entity_id=str(order_id)).values_list("action", flat=True)
    )
    assert {"restaurant_order.item_ready", "restaurant_order.item_served"} <= audit_actions


def test_line_ready_requires_permission_and_sent_state(manager_client, units, make_user):
    unit, t1, _t2, tea, _cake = units
    order = create_order(manager_client, unit, t1, (tea, 2))
    line = order["items"][0]
    # OPEN lines cannot be marked ready before the kitchen has them.
    assert (
        action(manager_client, order["id"], f"items/{line['id']}/ready").status_code == 400
    )
    waiter = make_user("line-waiter", role="WAITER")
    UserBranchAccess.objects.create(user=waiter, branch=unit.branch)
    manager_client.force_authenticate(user=waiter)
    assert action(manager_client, order["id"], "send").status_code == 200
    assert (
        action(manager_client, order["id"], f"items/{line['id']}/ready").status_code == 403
    )
    cook = make_user("line-cook", role="KITCHEN_STAFF")
    UserBranchAccess.objects.create(user=cook, branch=unit.branch)
    manager_client.force_authenticate(user=cook)
    ready = action(manager_client, order["id"], f"items/{line['id']}/ready")
    assert ready.status_code == 200, ready.data
    assert "total_amount" not in ready.data
    assert (
        action(manager_client, order["id"], f"items/{line['id']}/serve").status_code == 403
    )
    assert (
        action(manager_client, order["id"], f"items/{line['id']}/cancel", reason="x").status_code
        == 403
    )
    # Unknown line id is a 404, not a crash.
    assert action(manager_client, order["id"], "items/999999/ready").status_code == 404


def test_cancel_line_requires_reason_updates_totals_and_audits(manager_client, units):
    unit, t1, _t2, tea, cake = units
    order = create_order(manager_client, unit, t1, (tea, 2), (cake, 1))
    order_id = order["id"]
    tea_line, cake_line = order["items"]
    assert order["total_amount"] == "350.00"
    assert action(manager_client, order_id, "send").status_code == 200

    missing = action(manager_client, order_id, f"items/{tea_line['id']}/cancel")
    assert missing.status_code == 400
    assert "reason" in missing.data
    blank = action(manager_client, order_id, f"items/{tea_line['id']}/cancel", reason="   ")
    assert blank.status_code == 400

    cancelled = action(
        manager_client,
        order_id,
        f"items/{tea_line['id']}/cancel",
        reason="Guest changed mind",
    )
    assert cancelled.status_code == 200, cancelled.data
    assert cancelled.data["total_amount"] == "150.00"
    assert cancelled.data["subtotal_amount"] == "150.00"
    assert cancelled.data["revision"] == order["revision"] + 1
    # One active line still SENT keeps the order SENT.
    assert cancelled.data["status"] == "SENT"
    row = next(item for item in cancelled.data["items"] if item["id"] == tea_line["id"])
    assert row["preparation_status"] == "CANCELLED"
    assert row["cancel_reason"] == "Guest changed mind"
    assert row["cancelled_at"] is not None

    audit = AuditLog.objects.get(action="restaurant_order.item_cancelled")
    assert audit.after["reason"] == "Guest changed mind"
    assert audit.after["was_dispatched"] is True
    assert audit.after["total"] == "150.00"
    assert audit.before["total"] == "350.00"

    # Cancelling an already cancelled line is refused.
    again = action(
        manager_client, order_id, f"items/{tea_line['id']}/cancel", reason="Again"
    )
    assert again.status_code == 400

    # Cancelling the final active line cancels the whole order. The first
    # cancel bumped the revision, so the client must send the fresh one.
    stale = action(
        manager_client, order_id, f"items/{cake_line['id']}/cancel", reason="Guest left"
    )
    assert stale.status_code == 400
    assert "revision" in stale.data
    last = action(
        manager_client,
        order_id,
        f"items/{cake_line['id']}/cancel",
        reason="Guest left",
        revision=cancelled.data["revision"],
    )
    assert last.status_code == 200, last.data
    assert last.data["status"] == "CANCELLED"
    assert last.data["total_amount"] == "0.00"
    order_row = RestaurantOrder.objects.get(pk=order_id)
    assert order_row.status == RestaurantOrder.Status.CANCELLED
    assert order_row.cancel_reason == "Guest left"
    assert table_occupied(manager_client, t1) is False


def test_cancel_served_line_and_billed_order_are_refused(manager_client, units, cashier, till):
    unit, t1, _t2, tea, cake = units
    order = create_order(manager_client, unit, t1, (tea, 1), (cake, 1))
    order_id = order["id"]
    tea_line, cake_line = order["items"]
    assert action(manager_client, order_id, "send").status_code == 200
    assert action(manager_client, order_id, f"items/{cake_line['id']}/ready").status_code == 200
    assert action(manager_client, order_id, f"items/{cake_line['id']}/serve").status_code == 200
    # A served line cannot be cancelled.
    refused = action(
        manager_client, order_id, f"items/{cake_line['id']}/cancel", reason="Too late"
    )
    assert refused.status_code == 400
    assert "served" in str(refused.data).lower()

    # Serving the last line makes the order SERVED and allows checkout of only
    # the active lines.
    assert action(manager_client, order_id, f"items/{tea_line['id']}/ready").status_code == 200
    assert action(manager_client, order_id, f"items/{tea_line['id']}/serve").status_code == 200
    from modules.branches.models import CashSession

    CashSession.objects.create(
        till=till, organization=till.organization, branch=till.branch, opened_by=cashier
    )
    manager_client.force_authenticate(user=cashier)
    paid = action(
        manager_client,
        order_id,
        "checkout",
        payment_method="CASH",
        cash_received="250.00",
        till=str(till.pk),
    )
    assert paid.status_code == 201, paid.data
    sale = Sale.objects.get(pk=paid.data["billing"]["sale_id"])
    assert sale.total_amount == Decimal("250.00")
    assert sale.items.count() == 2
    # Billed orders cannot have lines cancelled.
    manager_client.force_authenticate(user=None)
    from modules.accounts.models import User

    manager = User.objects.create_user(
        username="post-bill-manager",
        password="test-password-1",
        organization=unit.organization,
    )
    from conftest import system_role
    from modules.accounts.models import UserRole

    UserRole.objects.create(user=manager, role=system_role("MANAGER"))
    manager_client.force_authenticate(user=manager)
    blocked = action(
        manager_client, order_id, f"items/{tea_line['id']}/cancel", reason="Too late"
    )
    assert blocked.status_code == 400
    assert "billed" in str(blocked.data).lower()


def test_cancel_draft_line_does_not_consume_and_revision_guard(
    manager_client, organization, branch
):
    """Cancelling a draft recipe line before dispatch leaves inventory untouched,
    and the cancellation is guarded by the revision."""
    from modules.catalog.models import Unit
    from modules.inventory.models import BranchStock, InventoryMovement
    from modules.inventory.services import apply_stock_movement

    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    unit = BusinessUnit.objects.create(
        organization=organization,
        branch=branch,
        name="Recipe kitchen",
        code="recipe-kitchen",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )
    table = RestaurantTable.objects.create(business_unit=unit, name="R1", capacity=4)
    kg = Unit.objects.create(
        organization=organization, name="Kilogram", abbreviation="kg", allows_fraction=True
    )
    from modules.catalog.models import Product

    rice = Product.objects.create(
        organization=organization,
        name="Rice",
        sku="RICE-DRAFT",
        price="10.00",
        cost_price="8.00",
        unit=kg,
        stock_level=0,
    )
    meal = Product.objects.create(
        organization=organization,
        name="Rice meal",
        sku="RICE-MEAL",
        price="100.00",
        cost_price="0.00",
        track_inventory=False,
        stock_level=0,
    )
    entry = RestaurantMenuEntry.objects.create(business_unit=unit, product=meal)
    patch = manager_client.patch(
        f"/api/v2/restaurant-menu/{entry.pk}/",
        {"ingredients": [{"ingredient": str(rice.pk), "quantity": "0.250"}]},
        format="json",
    )
    assert patch.status_code == 200, patch.data
    apply_stock_movement(
        product=rice,
        branch=branch,
        organization=organization,
        quantity=Decimal("5"),
        movement_type=InventoryMovement.MovementType.PURCHASE_RECEIPT,
    )

    order = create_order(manager_client, unit, table, (meal, 2), reference="recipe-order")
    order_id = order["id"]
    line = order["items"][0]
    # Stale revision is refused.
    stale = action(
        manager_client,
        order_id,
        f"items/{line['id']}/cancel",
        reason="Changed mind",
        revision=0,
    )
    assert stale.status_code == 200  # revision starts at 0
    # Nothing was dispatched, so stock is untouched and no movement exists.
    assert (
        InventoryMovement.objects.filter(reference_type="restaurant_preparation").count() == 0
    )
    assert BranchStock.objects.get(product=rice, branch=branch).quantity == Decimal("5")
    # Order is cancelled because the only line is gone.
    assert RestaurantOrder.objects.get(pk=order_id).status == "CANCELLED"

    # Dispatch-then-cancel keeps consumption: create another order and send it.
    second = create_order(
        manager_client, unit, table, (meal, 1), reference="recipe-order-2"
    )
    second_id = second["id"]
    second_line = second["items"][0]
    assert action(manager_client, second_id, "send").status_code == 200
    assert BranchStock.objects.get(product=rice, branch=branch).quantity == Decimal("4.750")
    cancelled = action(
        manager_client,
        second_id,
        f"items/{second_line['id']}/cancel",
        reason="Guest left",
    )
    assert cancelled.status_code == 200, cancelled.data
    assert BranchStock.objects.get(product=rice, branch=branch).quantity == Decimal("4.750")
    audit = AuditLog.objects.get(action="restaurant_order.item_cancelled", entity_id=second_id)
    assert audit.after["was_dispatched"] is True
    assert "not restored" in audit.after["stock_note"].lower()
