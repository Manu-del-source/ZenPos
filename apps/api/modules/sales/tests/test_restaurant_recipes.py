"""Recipe management and preparation stock are separate from sale settlement."""

from decimal import Decimal

import pytest

from modules.accounts.models import UserBranchAccess
from modules.branches.models import CashSession
from modules.catalog.models import Unit
from modules.core.models import AuditLog
from modules.inventory.models import BranchStock, InventoryMovement
from modules.inventory.services import apply_stock_movement
from modules.organizations.models import BusinessUnit, Organization
from modules.sales.models import RestaurantMenuEntry, RestaurantOrder, Sale, SaleReturn
from modules.sales.services import reserve_sale_stock, restore_sale_stock

pytestmark = pytest.mark.django_db
MENU = "/api/v2/restaurant-menu/"
ORDERS = "/api/v2/restaurant-orders/"
SALES = "/api/v2/sales/"


def stock(product, branch, quantity):
    apply_stock_movement(
        product=product,
        branch=branch,
        organization=branch.organization,
        quantity=Decimal(quantity),
        movement_type=InventoryMovement.MovementType.PURCHASE_RECEIPT,
    )


def balance(product, branch):
    return BranchStock.objects.get(product=product, branch=branch).quantity


def recipe_rows(*pairs):
    return [{"ingredient": str(product.pk), "quantity": qty} for product, qty in pairs]


def patch_recipe(client, entry, rows):
    return client.patch(f"{MENU}{entry.pk}/", {"ingredients": rows}, format="json")


@pytest.fixture
def kitchen(organization, branch, other_branch, make_product):
    organization.business_type = Organization.BusinessType.HYBRID
    organization.save(update_fields=["business_type"])
    unit = BusinessUnit.objects.create(
        organization=organization,
        branch=branch,
        name="Kitchen",
        code="kitchen",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )
    other = BusinessUnit.objects.create(
        organization=organization,
        branch=other_branch,
        name="Kitchen",
        code="kitchen",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )
    kg = Unit.objects.create(
        organization=organization, name="Kilogram", abbreviation="kg", allows_fraction=True
    )
    piece = Unit.objects.create(
        organization=organization, name="Piece", abbreviation="pc", allows_fraction=False
    )
    meal = make_product(name="Rice and egg", track_inventory=False, stock_level=0)
    rice = make_product(name="Rice", unit=kg, stock_level=0, cost_price="80.00")
    egg = make_product(name="Egg", unit=piece, stock_level=0, cost_price="10.00")
    entry = RestaurantMenuEntry.objects.create(business_unit=unit, product=meal)
    other_entry = RestaurantMenuEntry.objects.create(business_unit=other, product=meal)
    stock(rice, branch, "10")
    stock(egg, branch, "20")
    return unit, entry, rice, egg, other_entry


@pytest.fixture
def configured(manager_client, kitchen):
    unit, entry, rice, egg, _ = kitchen
    response = patch_recipe(manager_client, entry, recipe_rows((rice, "0.250"), (egg, "1")))
    assert response.status_code == 200, response.data
    assert len(response.data["ingredients"]) == 2
    return unit, entry, rice, egg


def make_order(client, unit, *lines, reference="meal"):
    response = client.post(
        ORDERS,
        {
            "branch": str(unit.branch_id),
            "business_unit": str(unit.pk),
            "client_reference": reference,
            "order_type": "TAKEAWAY",
            "items": [
                {"product": str(product.pk), "quantity": quantity, "notes": str(index)}
                for index, (product, quantity) in enumerate(lines)
            ],
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    return RestaurantOrder.objects.get(pk=response.data["id"])


def transition(client, order, action, **data):
    return client.post(f"{ORDERS}{order.pk}/{action}/", data, format="json")


def prep_rows(order):
    return InventoryMovement.objects.filter(
        reference_type="restaurant_preparation", reference_id=str(order.pk)
    )


def test_manager_recipe_validation_and_scoping(
    manager_client, kitchen, foreign_product, make_user, rival_user
):
    unit, entry, rice, egg, other_entry = kitchen
    valid = recipe_rows((rice, "0.125"), (egg, "2"))
    response = patch_recipe(manager_client, entry, valid)
    assert response.status_code == 200, response.data
    ingredients = {row["ingredient_name"]: row for row in response.json()["ingredients"]}
    assert ingredients["Rice"]["quantity"] == "0.125"
    assert ingredients["Rice"]["unit_abbreviation"] == "kg"
    assert ingredients["Egg"]["quantity"] == "2.000"
    assert AuditLog.objects.filter(action="restaurant_recipe.updated").exists()
    assert other_entry.ingredients.count() == 0

    invalid = [
        recipe_rows((rice, "0")),
        recipe_rows((rice, "-1")),
        recipe_rows((rice, "0.0001")),
        recipe_rows((egg, "0.5")),
        recipe_rows((rice, "1"), (rice, "2")),
        recipe_rows((entry.product, "1")),
        recipe_rows((foreign_product, "1")),
        [{"ingredient": str(rice.pk)}],
    ]
    for rows in invalid:
        rejected = patch_recipe(manager_client, entry, rows)
        assert rejected.status_code == 400, rejected.data
        assert entry.ingredients.count() == 2

    tracked_entry = RestaurantMenuEntry.objects.create(business_unit=unit, product=rice)
    assert patch_recipe(manager_client, tracked_entry, recipe_rows((egg, "1"))).status_code == 400

    waiter = make_user("recipe-waiter", role="WAITER")
    manager_client.force_authenticate(user=waiter)
    assert patch_recipe(manager_client, entry, valid).status_code == 403
    posted = make_user("recipe-manager", role="MANAGER")
    UserBranchAccess.objects.create(user=posted, branch=unit.branch)
    manager_client.force_authenticate(user=posted)
    assert patch_recipe(manager_client, other_entry, valid).status_code == 404
    manager_client.force_authenticate(user=rival_user)
    assert manager_client.get(f"{MENU}{entry.pk}/").status_code == 404


def test_dispatch_aggregates_and_cancellation_does_not_restore(
    manager_client, configured, make_user
):
    unit, entry, rice, egg = configured
    meal = entry.product
    order = make_order(manager_client, unit, (meal, 1), (meal, 2))
    assert prep_rows(order).count() == 0
    assert balance(rice, unit.branch) == Decimal("10")
    waiter = make_user("prep-waiter", role="WAITER")
    UserBranchAccess.objects.create(user=waiter, branch=unit.branch)
    manager_client.force_authenticate(user=waiter)
    sent = transition(manager_client, order, "send")
    assert sent.status_code == 200, sent.data
    assert balance(rice, unit.branch) == Decimal("9.250")
    assert balance(egg, unit.branch) == Decimal("17")
    assert prep_rows(order).count() == 2
    row = prep_rows(order).get(product=rice)
    assert row.quantity == Decimal("-0.750")
    assert row.movement_type == InventoryMovement.MovementType.RESTAURANT_USE
    assert row.business_unit_id == unit.pk
    assert row.actor_id == waiter.pk
    assert row.unit_cost == Decimal("80")
    assert all("recipe_snapshot" not in line for line in sent.data["items"])
    assert transition(manager_client, order, "send").status_code == 400
    assert prep_rows(order).count() == 2

    next_order = make_order(manager_client, unit, (meal, 1), reference="second")
    assert transition(manager_client, next_order, "send").status_code == 200
    assert balance(rice, unit.branch) == Decimal("9.000")
    rice.refresh_from_db()
    assert rice.stock_level == 9  # No cumulative truncation of fractional stock.

    # Cancellation before dispatch is free; cancellation after dispatch
    # retains the committed stock. A manager can post an actual stock count.
    untouched = make_order(manager_client, unit, (meal, 1), reference="cancel-open")
    manager_client.force_authenticate(user=make_user("cancel-manager", role="MANAGER"))
    assert transition(manager_client, untouched, "cancel", reason="Cancelled").status_code == 200
    assert prep_rows(untouched).count() == 0
    assert transition(manager_client, order, "cancel", reason="Customer left").status_code == 200
    assert balance(rice, unit.branch) == Decimal("9")
    assert prep_rows(order).count() == 2


def test_missing_branch_stock_rejects_entire_dispatch(
    manager_client, kitchen, configured, other_branch
):
    _unit, _entry, rice, egg, other_entry = kitchen
    other = other_entry.business_unit
    data = recipe_rows((rice, "0.250"), (egg, "1"))
    assert patch_recipe(manager_client, other_entry, data).status_code == 200
    # Only rice is stocked here. Eggs are in the first branch, not transferable
    # just because the organization-wide catalogue says they are available.
    stock(rice, other_branch, "2")
    order = make_order(manager_client, other, (other_entry.product, 1))
    result = transition(manager_client, order, "send")
    assert result.status_code == 400, result.data
    assert "Egg" in str(result.data)
    order.refresh_from_db()
    assert order.status == RestaurantOrder.Status.OPEN
    assert prep_rows(order).count() == 0
    assert balance(rice, other_branch) == Decimal("2")
    assert not order.items.get().recipe_snapshot
    stock(egg, other_branch, "2")
    assert transition(manager_client, order, "send").status_code == 200
    assert balance(rice, other_branch) == Decimal("1.750")
    assert balance(egg, other_branch) == Decimal("1")


def test_changed_unit_requires_reconfiguring_recipe(manager_client, configured):
    unit, entry, rice, egg = configured
    rice.unit = egg.unit
    rice.save(update_fields=["unit"])
    order = make_order(manager_client, unit, (entry.product, 1))
    response = transition(manager_client, order, "send")
    assert response.status_code == 400, response.data
    assert "unit" in str(response.data)
    assert prep_rows(order).count() == 0
    assert balance(rice, unit.branch) == Decimal("10")


def open_shift(till, cashier):
    CashSession.objects.create(
        till=till, organization=till.organization, branch=till.branch, opened_by=cashier
    )


def served(client, order):
    for action in ("send", "ready", "serve"):
        response = transition(client, order, action)
        assert response.status_code == 200, response.data


def test_checkout_and_refund_preserve_preparation_and_cost_snapshot(
    manager_client, configured, cashier, till, supervisor
):
    unit, entry, rice, egg = configured
    meal = entry.product
    order = make_order(manager_client, unit, (meal, 2))
    served(manager_client, order)
    assert balance(rice, unit.branch) == Decimal("9.500")
    assert balance(egg, unit.branch) == Decimal("18")
    # Recipe edits after the ticket was sent are not applied retroactively.
    assert patch_recipe(manager_client, entry, []).status_code == 200
    rice.cost_price = Decimal("500")
    rice.save(update_fields=["cost_price"])
    meal.track_inventory = True
    meal.save(update_fields=["track_inventory"])

    open_shift(till, cashier)
    manager_client.force_authenticate(user=cashier)
    data = {"payment_method": "CASH", "cash_received": "200", "till": str(till.pk)}
    paid = transition(manager_client, order, "checkout", **data)
    assert paid.status_code == 201, paid.data
    assert paid.data["billing"]["status"] == "PAID"
    assert transition(manager_client, order, "checkout", **data).status_code == 200
    sale = Sale.objects.get(pk=paid.data["billing"]["sale_id"])
    item = sale.items.get()
    assert item.prepared_meal
    assert item.unit_cost == Decimal("30.00")
    assert not InventoryMovement.objects.filter(
        reference_type="sale", reference_id=str(sale.pk)
    ).exists()
    assert not BranchStock.objects.filter(product=meal).exists()
    assert balance(rice, unit.branch) == Decimal("9.500")
    assert prep_rows(order).count() == 2

    refund = manager_client.post(
        f"{SALES}{sale.pk}/returns/",
        {
            "reason": "OTHER",
            "refund_method": "CASH",
            "lines": [{"sale_item": item.pk, "quantity": 1, "restock": True}],
        },
        format="json",
    )
    assert refund.status_code == 200, refund.data
    assert refund.data["lines"][0]["restock"] is False
    manager_client.force_authenticate(user=supervisor)
    result = manager_client.post(f"/api/v2/returns/{refund.data['id']}/complete/")
    assert result.status_code == 200, result.data
    assert result.data["status"] == SaleReturn.Status.COMPLETED
    assert not BranchStock.objects.filter(product=meal).exists()
    assert balance(rice, unit.branch) == Decimal("9.500")
    assert balance(egg, unit.branch) == Decimal("18")


def test_mpesa_retry_only_releases_and_reserves_regular_stock(
    manager_client, configured, cashier, till, product
):
    unit, entry, rice, egg = configured
    RestaurantMenuEntry.objects.create(business_unit=unit, product=product)
    order = make_order(manager_client, unit, (entry.product, 1), (product, 1))
    served(manager_client, order)
    open_shift(till, cashier)
    manager_client.force_authenticate(user=cashier)
    response = transition(
        manager_client, order, "checkout", payment_method="MPESA", till=str(till.pk)
    )
    assert response.status_code == 201, response.data
    sale = Sale.objects.get(pk=response.data["billing"]["sale_id"])
    assert balance(product, unit.branch) == Decimal("49")
    assert restore_sale_stock(sale=sale, actor=cashier, reason="failed STK") == 1
    assert balance(product, unit.branch) == Decimal("50")
    assert reserve_sale_stock(sale=sale, actor=cashier, reason="retry") == 1
    assert balance(product, unit.branch) == Decimal("49")
    assert balance(rice, unit.branch) == Decimal("9.750")
    assert balance(egg, unit.branch) == Decimal("19")
    assert prep_rows(order).count() == 2


def test_recipe_dish_cannot_bypass_restaurant_dispatch(
    manager_client, configured, cashier, product
):
    unit, entry, rice, _egg = configured
    manager_client.force_authenticate(user=cashier)
    payload = {
        "branch": str(unit.branch_id),
        "business_unit": str(unit.pk),
        "payment_method": "CASH",
        "items": [{"product": str(entry.product_id), "quantity": 1, "prepared_meal": True}],
    }
    rejected = manager_client.post(SALES, payload, format="json")
    assert rejected.status_code == 400, rejected.data
    assert Sale.objects.count() == 0
    # Supermarket products still use the normal checkout path.
    retail = unit.branch.business_units.get(unit_type=BusinessUnit.UnitType.RETAIL)
    payload["business_unit"] = str(retail.pk)
    payload["items"] = [{"product": str(product.pk), "quantity": 1, "prepared_meal": True}]
    result = manager_client.post(SALES, payload, format="json")
    assert result.status_code == 201, result.data
    assert not Sale.objects.get(pk=result.data["id"]).items.get().prepared_meal
    assert balance(product, unit.branch) == Decimal("49")
    assert balance(rice, unit.branch) == Decimal("10")
