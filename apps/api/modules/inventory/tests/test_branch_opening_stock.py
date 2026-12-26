"""Branch-scoped inventory permissions and opening stock.

An Inventory Manager is normally posted to one or two branches and holds
``inventory.adjust`` *at those branches*, not organization-wide. Registering a
product with opening stock used to demand an organization-wide grant, so the
very people who own stock accuracy could not open a balance at their own shop.

These tests pin the corrected rule:

* a branch-scoped grant is enough to open and adjust stock **at that branch**;
* a branch the caller is not posted to is refused, with a message that says so;
* a head-office (organization-wide) adjustment still needs an unrestricted
  grant, and has to be asked for explicitly;
* opening stock is recorded once per product and branch, is replay-safe, and
  leaves a ledger row naming the employee, branch, quantity, time and reason.
"""

from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from conftest import TEST_PASSWORD, system_role
from modules.accounts.models import User, UserBranchAccess, UserRole
from modules.catalog.models import Product
from modules.inventory.models import BranchStock, InventoryMovement, StockAdjustment

pytestmark = pytest.mark.django_db

ADJUSTMENTS_URL = "/api/v2/adjustments/"
OPENING_STOCK_URL = "/api/v2/opening-stock/"
PRODUCTS_URL = "/api/v2/products/"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_inventory_manager(*, username, organization, granted_branches=(), posted_branches=None):
    """An INVENTORY_MANAGER granted at ``granted_branches`` only.

    ``granted_branches`` empty means an unrestricted, head-office grant.
    ``posted_branches`` defaults to the granted branches; pass a wider list to
    model someone who may sign in at a branch where their role was not granted.
    """
    role = system_role("INVENTORY_MANAGER")
    user = User.objects.create_user(
        username=username, password=TEST_PASSWORD, organization=organization
    )
    if granted_branches:
        for branch in granted_branches:
            UserRole.objects.create(user=user, role=role, branch=branch)
    else:
        UserRole.objects.create(user=user, role=role)
    for branch in granted_branches if posted_branches is None else posted_branches:
        UserBranchAccess.objects.create(user=user, branch=branch)
    return user


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def product_payload(*, name, opening_stock=None, branch=None, reference="", reason=""):
    payload = {
        "name": name,
        "sku": f"SKU-{name.replace(' ', '-').upper()}",
        "barcode": "",
        "price": "150.00",
        "cost_price": "120.00",
        "track_inventory": True,
        "unit": None,
    }
    if opening_stock is not None:
        payload["opening_stock"] = str(opening_stock)
        payload["opening_stock_reason"] = reason or "Opening stock"
        if reference:
            payload["opening_stock_reference"] = reference
    if branch is not None:
        payload["opening_stock_branch"] = str(branch.pk)
    return payload


def opening_stock_payload(
    *, product, branch, quantity, reference="", reason="Counted on the shelf"
):
    payload = {
        "product": str(product.pk),
        "branch": str(branch.pk),
        "quantity": str(quantity),
        "reason": reason,
    }
    if reference:
        payload["reference"] = reference
    return payload


def adjustment_payload(*, product, quantity, branch=None, scope=None, type_="RESTOCK", key=""):
    payload = {
        "product": str(product.pk),
        "quantity": quantity,
        "type": type_,
        "notes": "Delivery from supplier",
    }
    if branch is not None:
        payload["branch"] = str(branch.pk)
    if scope is not None:
        payload["scope"] = scope
    if key:
        payload["idempotency_key"] = key
    return payload


def opening_balance_rows(product):
    return InventoryMovement.objects.filter(
        product=product, movement_type=InventoryMovement.MovementType.OPENING_BALANCE
    )


# ---------------------------------------------------------------------------
# Single-branch Inventory Manager
# ---------------------------------------------------------------------------


class TestSingleBranchInventoryManager:
    def test_registers_a_product_and_opens_stock_at_the_assigned_branch(self, organization, branch):
        """The reported bug: this used to be a 403 about organization-wide grants."""
        manager = make_inventory_manager(
            username="im-one-branch", organization=organization, granted_branches=[branch]
        )

        response = client_for(manager).post(
            PRODUCTS_URL,
            product_payload(
                name="Sugar 2kg", opening_stock="12", branch=branch, reason="Opening stock"
            ),
            format="json",
        )

        assert response.status_code == 201, response.data
        product = Product.objects.get(pk=response.data["id"])
        product.refresh_from_db()
        assert product.stock_level == 12

        balance = BranchStock.objects.get(product=product, branch=branch)
        assert balance.quantity == Decimal("12.000")

        movement = opening_balance_rows(product).get()
        assert movement.branch_id == branch.pk
        assert movement.actor_id == manager.pk
        assert movement.quantity == Decimal("12.000")
        assert movement.quantity_before == Decimal("0.000")
        assert movement.quantity_after == Decimal("12.000")
        assert movement.reference_type == "opening_stock"
        assert movement.notes == "Opening stock"
        assert movement.created_at is not None

    def test_the_opening_balance_is_not_recorded_as_an_ordinary_adjustment(
        self, organization, branch
    ):
        manager = make_inventory_manager(
            username="im-one-branch-2", organization=organization, granted_branches=[branch]
        )

        response = client_for(manager).post(
            PRODUCTS_URL,
            product_payload(name="Rice 5kg", opening_stock="4", branch=branch),
            format="json",
        )

        assert response.status_code == 201, response.data
        assert StockAdjustment.objects.count() == 0
        assert opening_balance_rows(Product.objects.get(pk=response.data["id"])).count() == 1

    def test_a_zero_opening_quantity_registers_the_product_alone(self, organization, branch):
        manager = make_inventory_manager(
            username="im-zero-opening", organization=organization, granted_branches=[branch]
        )

        response = client_for(manager).post(
            PRODUCTS_URL,
            product_payload(name="Empty Shelf Item", opening_stock="0", branch=branch),
            format="json",
        )

        assert response.status_code == 201, response.data
        assert InventoryMovement.objects.count() == 0
        assert BranchStock.objects.count() == 0

    def test_a_product_without_opening_stock_is_registered_without_a_branch(
        self, organization, branch
    ):
        manager = make_inventory_manager(
            username="im-no-opening", organization=organization, granted_branches=[branch]
        )

        response = client_for(manager).post(
            PRODUCTS_URL, product_payload(name="Soap Bar"), format="json"
        )

        assert response.status_code == 201, response.data
        assert InventoryMovement.objects.count() == 0
        assert BranchStock.objects.count() == 0


# ---------------------------------------------------------------------------
# Multi-branch Inventory Manager
# ---------------------------------------------------------------------------


class TestMultiBranchInventoryManager:
    def test_can_open_stock_in_each_branch_they_are_granted(
        self, organization, branch, other_branch
    ):
        manager = make_inventory_manager(
            username="im-two-branches",
            organization=organization,
            granted_branches=[branch, other_branch],
        )
        client = client_for(manager)

        first = client.post(
            PRODUCTS_URL,
            product_payload(name="Maize Flour", opening_stock="6", branch=branch),
            format="json",
        )
        product = Product.objects.get(pk=first.data["id"])
        second = client.post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=other_branch, quantity="9"),
            format="json",
        )

        assert first.status_code == 201, first.data
        assert second.status_code == 201, second.data
        assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("6.000")
        assert BranchStock.objects.get(product=product, branch=other_branch).quantity == Decimal(
            "9.000"
        )
        assert opening_balance_rows(product).count() == 2

    def test_can_adjust_stock_at_each_granted_branch(self, organization, branch, other_branch):
        manager = make_inventory_manager(
            username="im-two-branches-adjust",
            organization=organization,
            granted_branches=[branch, other_branch],
        )
        client = client_for(manager)
        product = Product.objects.create(
            organization=organization,
            name="Cooking Oil",
            sku="OIL-1",
            price="300.00",
            cost_price="250.00",
            stock_level=0,
        )

        for target in (branch, other_branch):
            response = client.post(
                ADJUSTMENTS_URL,
                adjustment_payload(product=product, branch=target, quantity=3),
                format="json",
            )
            assert response.status_code == 201, response.data

        assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("3.000")
        assert BranchStock.objects.get(product=product, branch=other_branch).quantity == Decimal(
            "3.000"
        )

    def test_a_missing_branch_names_the_only_branch_to_send(self, organization, branch):
        """The single-branch answer is "use Westlands", not "branch required"."""
        manager = make_inventory_manager(
            username="im-missing-branch", organization=organization, granted_branches=[branch]
        )
        product = Product.objects.create(
            organization=organization,
            name="Napkin",
            sku="NAPKIN-1",
            price="15.00",
            cost_price="9.00",
            stock_level=0,
        )

        response = client_for(manager).post(
            ADJUSTMENTS_URL,
            adjustment_payload(product=product, quantity=2),
            format="json",
        )

        assert response.status_code == 400
        message = str(response.data["branch"])
        assert "Westlands" in message
        assert "branch" in message.lower()
        assert InventoryMovement.objects.count() == 0

    def test_a_branch_they_are_not_posted_to_is_refused(self, organization, branch, other_branch):
        manager = make_inventory_manager(
            username="im-two-branches-limited",
            organization=organization,
            granted_branches=[branch],
        )

        response = client_for(manager).post(
            PRODUCTS_URL,
            product_payload(name="Tea Leaves", opening_stock="5", branch=other_branch),
            format="json",
        )

        assert response.status_code == 403
        assert name_in_detail(response.data, "not posted")
        assert not Product.objects.filter(name="Tea Leaves").exists()
        assert InventoryMovement.objects.count() == 0

    def test_a_branch_not_granted_the_permission_is_refused_with_guidance(
        self, organization, branch, other_branch
    ):
        """Branch access alone is not authority: the role must be granted there."""
        manager = make_inventory_manager(
            username="im-access-not-role",
            organization=organization,
            granted_branches=[branch],
            posted_branches=[branch, other_branch],
        )

        response = client_for(manager).post(
            OPENING_STOCK_URL,
            opening_stock_payload(
                product=self._product(organization), branch=other_branch, quantity="2"
            ),
            format="json",
        )

        assert response.status_code == 403
        assert "inventory.adjust" in str(response.data)
        assert "not granted" in str(response.data)
        assert "ask an administrator" in str(response.data).lower()

    def test_adjusting_another_branch_is_refused(self, organization, branch, other_branch):
        manager = make_inventory_manager(
            username="im-adjust-elsewhere",
            organization=organization,
            granted_branches=[branch],
        )
        product = self._product(organization)

        response = client_for(manager).post(
            ADJUSTMENTS_URL,
            adjustment_payload(product=product, branch=other_branch, quantity=4),
            format="json",
        )

        assert response.status_code == 403
        assert name_in_detail(response.data, "not posted")
        product.refresh_from_db()
        assert product.stock_level == 0
        assert InventoryMovement.objects.count() == 0

    def test_adjustment_listing_hides_other_branches(self, organization, branch, other_branch):
        manager = make_inventory_manager(
            username="im-listing",
            organization=organization,
            granted_branches=[branch, other_branch],
        )
        product = self._product(organization)
        client = client_for(manager)
        for target in (branch, other_branch):
            client.post(
                ADJUSTMENTS_URL,
                adjustment_payload(product=product, branch=target, quantity=1),
                format="json",
            )

        response = client.get(ADJUSTMENTS_URL, {"branch": str(other_branch.pk)})

        assert response.status_code == 200
        assert response.data["count"] == 1

    @staticmethod
    def _product(organization):
        return Product.objects.create(
            organization=organization,
            name="Salt 1kg",
            sku="SALT-1",
            price="40.00",
            cost_price="30.00",
            stock_level=0,
        )


# ---------------------------------------------------------------------------
# Opening stock: context, idempotency, ledger facts
# ---------------------------------------------------------------------------


class TestOpeningStock:
    def test_a_branch_is_required_for_opening_stock(self, organization, branch):
        manager = make_inventory_manager(
            username="im-no-branch", organization=organization, granted_branches=[branch]
        )

        response = client_for(manager).post(
            PRODUCTS_URL,
            product_payload(name="Bread", opening_stock="8"),
            format="json",
        )

        assert response.status_code == 400
        assert "opening_stock_branch" in response.data
        assert "branch" in str(response.data["opening_stock_branch"]).lower()
        assert not Product.objects.filter(name="Bread").exists()

    def test_replaying_the_same_reference_does_not_add_stock_twice(self, organization, branch):
        manager = make_inventory_manager(
            username="im-replay", organization=organization, granted_branches=[branch]
        )
        product = Product.objects.create(
            organization=organization,
            name="Milk Sachet",
            sku="MILK-S",
            price="60.00",
            cost_price="45.00",
            stock_level=0,
        )
        client = client_for(manager)
        payload = opening_stock_payload(
            product=product, branch=branch, quantity="10", reference="open-milk-001"
        )

        first = client.post(OPENING_STOCK_URL, payload, format="json")
        second = client.post(OPENING_STOCK_URL, payload, format="json")

        assert first.status_code == 201, first.data
        assert second.status_code == 200, second.data
        assert second.data["replayed"] is True
        assert opening_balance_rows(product).count() == 1
        assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("10.000")
        product.refresh_from_db()
        assert product.stock_level == 10

    def test_replaying_a_product_registration_does_not_create_a_second_product(
        self, organization, branch
    ):
        manager = make_inventory_manager(
            username="im-replay-product", organization=organization, granted_branches=[branch]
        )
        client = client_for(manager)
        payload = product_payload(
            name="Yoghurt 500ml", opening_stock="7", branch=branch, reference="reg-yoghurt-1"
        )

        first = client.post(PRODUCTS_URL, payload, format="json")
        second = client.post(PRODUCTS_URL, payload, format="json")

        assert first.status_code == 201, first.data
        assert second.status_code == 201, second.data
        assert second.data["id"] == first.data["id"]
        product = Product.objects.get(pk=first.data["id"])
        assert Product.objects.filter(name="Yoghurt 500ml").count() == 1
        assert opening_balance_rows(product).count() == 1
        assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("7.000")

    def test_registration_replay_allows_the_same_sku_and_barcode(self, organization, branch):
        manager = make_inventory_manager(
            username="im-replay-barcode", organization=organization, granted_branches=[branch]
        )
        client = client_for(manager)
        payload = product_payload(
            name="Barcode Yoghurt",
            opening_stock="7",
            branch=branch,
            reference="reg-barcode-yoghurt-1",
        )
        payload["barcode"] = "4006381333931"

        first = client.post(PRODUCTS_URL, payload, format="json")
        second = client.post(PRODUCTS_URL, payload, format="json")

        assert first.status_code == 201, first.data
        assert second.status_code == 201, second.data
        assert second.data["id"] == first.data["id"]
        product = Product.objects.get(pk=first.data["id"])
        assert product.barcodes.count() == 1
        assert opening_balance_rows(product).count() == 1

    def test_registration_reference_rejects_a_changed_payload(self, organization, branch):
        manager = make_inventory_manager(
            username="im-replay-mismatch", organization=organization, granted_branches=[branch]
        )
        client = client_for(manager)
        first = client.post(
            PRODUCTS_URL,
            product_payload(
                name="Original Yoghurt",
                opening_stock="7",
                branch=branch,
                reference="reg-yoghurt-mismatch",
            ),
            format="json",
        )
        second = client.post(
            PRODUCTS_URL,
            product_payload(
                name="Changed Yoghurt",
                opening_stock="7",
                branch=branch,
                reference="reg-yoghurt-mismatch",
            ),
            format="json",
        )

        assert first.status_code == 201, first.data
        assert second.status_code == 400
        assert "different registration" in str(second.data)
        assert Product.objects.filter(name__endswith="Yoghurt").count() == 1
        assert InventoryMovement.objects.count() == 1

    def test_a_second_opening_balance_is_refused_with_next_step_guidance(
        self, organization, branch
    ):
        manager = make_inventory_manager(
            username="im-second-open", organization=organization, granted_branches=[branch]
        )
        product = Product.objects.create(
            organization=organization,
            name="Cooking Fat",
            sku="FAT-1",
            price="200.00",
            cost_price="160.00",
            stock_level=0,
        )
        client = client_for(manager)

        first = client.post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=branch, quantity="5", reference="fat-1"),
            format="json",
        )
        second = client.post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=branch, quantity="5", reference="fat-2"),
            format="json",
        )

        assert first.status_code == 201, first.data
        assert second.status_code == 400
        detail = str(second.data)
        assert "Goods Receiving" in detail
        assert "stock adjustment" in detail.lower()
        assert opening_balance_rows(product).count() == 1
        assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("5.000")

    def test_opening_stock_is_refused_for_a_product_that_already_holds_stock(
        self, organization, branch, product
    ):
        manager = make_inventory_manager(
            username="im-existing-stock", organization=organization, granted_branches=[branch]
        )

        response = client_for(manager).post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=branch, quantity="1"),
            format="json",
        )

        assert response.status_code == 400
        assert "Goods Receiving" in str(response.data)
        product.refresh_from_db()
        assert product.stock_level == 50
        assert InventoryMovement.objects.count() == 0

    def test_a_failed_registration_leaves_no_product_behind(
        self, organization, branch, other_branch
    ):
        """Product creation and its opening balance share one transaction."""
        manager = make_inventory_manager(
            username="im-atomic",
            organization=organization,
            granted_branches=[branch, other_branch],
        )
        client = client_for(manager)
        first = client.post(
            PRODUCTS_URL,
            product_payload(
                name="Butter 250g", opening_stock="3", branch=branch, reference="shared-ref"
            ),
            format="json",
        )
        assert first.status_code == 201, first.data

        # Same reference, different product and branch: the retry cannot be a
        # replay, so the registration must fail as a whole.
        second = client.post(
            PRODUCTS_URL,
            product_payload(
                name="Butter 500g",
                opening_stock="3",
                branch=other_branch,
                reference="shared-ref",
            ),
            format="json",
        )

        assert second.status_code == 400
        assert not Product.objects.filter(name="Butter 500g").exists()

    def test_a_branch_from_another_organization_is_refused(
        self, organization, branch, foreign_branch
    ):
        manager = make_inventory_manager(
            username="im-foreign-branch", organization=organization, granted_branches=[branch]
        )
        product = Product.objects.create(
            organization=organization,
            name="Matchbox",
            sku="MATCH-1",
            price="10.00",
            cost_price="5.00",
            stock_level=0,
        )

        response = client_for(manager).post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=foreign_branch, quantity="1"),
            format="json",
        )

        assert response.status_code == 400
        assert "different organization" in str(response.data)
        assert InventoryMovement.objects.count() == 0

    def test_opening_stock_needs_stock_tracking(self, organization, branch):
        manager = make_inventory_manager(
            username="im-untracked", organization=organization, granted_branches=[branch]
        )
        product = Product.objects.create(
            organization=organization,
            name="Delivery Service",
            sku="SERVICE-1",
            price="100.00",
            cost_price="0.00",
            stock_level=0,
            track_inventory=False,
        )

        response = client_for(manager).post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=branch, quantity="1"),
            format="json",
        )

        assert response.status_code == 400
        assert "stock tracking" in str(response.data)
        assert InventoryMovement.objects.count() == 0

    def test_a_cashier_cannot_open_stock(self, organization, branch):
        manager = make_inventory_manager(
            username="im-helper", organization=organization, granted_branches=[branch]
        )
        product = Product.objects.create(
            organization=organization,
            name="Pen",
            sku="PEN-1",
            price="20.00",
            cost_price="10.00",
            stock_level=0,
        )
        cashier = User.objects.create_user(
            username="cashier-opening", password=TEST_PASSWORD, organization=organization
        )
        UserRole.objects.create(user=cashier, role=system_role("CASHIER"), branch=branch)
        UserBranchAccess.objects.create(user=cashier, branch=branch)

        response = client_for(cashier).post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=branch, quantity="1"),
            format="json",
        )

        assert response.status_code == 403
        assert InventoryMovement.objects.count() == 0
        assert manager is not None


# ---------------------------------------------------------------------------
# Organization-wide adjustments stay privileged
# ---------------------------------------------------------------------------


class TestOrganizationWideAdjustments:
    def test_a_branch_scoped_manager_cannot_make_an_organization_wide_adjustment(
        self, organization, branch
    ):
        manager = make_inventory_manager(
            username="im-branch-only-global",
            organization=organization,
            granted_branches=[branch],
        )
        product = Product.objects.create(
            organization=organization,
            name="Broom",
            sku="BROOM-1",
            price="250.00",
            cost_price="200.00",
            stock_level=0,
        )

        response = client_for(manager).post(
            ADJUSTMENTS_URL,
            adjustment_payload(product=product, quantity=5, scope="organization"),
            format="json",
        )

        assert response.status_code == 403
        assert "organization-wide" in str(response.data)
        assert "branch" in str(response.data)
        product.refresh_from_db()
        assert product.stock_level == 0
        assert InventoryMovement.objects.count() == 0

    def test_an_organization_wide_manager_may_adjust_without_a_branch(self, organization):
        manager = make_inventory_manager(
            username="im-head-office", organization=organization, granted_branches=[]
        )
        product = Product.objects.create(
            organization=organization,
            name="Bucket",
            sku="BUCKET-1",
            price="300.00",
            cost_price="220.00",
            stock_level=0,
        )

        response = client_for(manager).post(
            ADJUSTMENTS_URL,
            adjustment_payload(product=product, quantity=5, scope="organization"),
            format="json",
        )

        assert response.status_code == 201, response.data
        product.refresh_from_db()
        assert product.stock_level == 5
        movement = InventoryMovement.objects.get()
        assert movement.branch_id is None
        assert StockAdjustment.objects.get().branch_id is None

    def test_a_branch_adjustment_for_an_organization_wide_manager_names_its_branch(
        self, organization, branch
    ):
        manager = make_inventory_manager(
            username="im-head-office-branch", organization=organization, granted_branches=[]
        )
        product = Product.objects.create(
            organization=organization,
            name="Lantern",
            sku="LANTERN-1",
            price="900.00",
            cost_price="700.00",
            stock_level=0,
        )

        response = client_for(manager).post(
            ADJUSTMENTS_URL,
            adjustment_payload(product=product, branch=branch, quantity=2),
            format="json",
        )

        assert response.status_code == 201, response.data
        assert StockAdjustment.objects.get().branch_id == branch.pk
        assert InventoryMovement.objects.get().branch_id == branch.pk

    def test_an_adjustment_without_a_branch_must_say_it_is_organization_wide(self, organization):
        manager = make_inventory_manager(
            username="im-ambiguous", organization=organization, granted_branches=[]
        )
        product = Product.objects.create(
            organization=organization,
            name="Padlock",
            sku="LOCK-1",
            price="450.00",
            cost_price="350.00",
            stock_level=0,
        )

        response = client_for(manager).post(
            ADJUSTMENTS_URL,
            adjustment_payload(product=product, quantity=1),
            format="json",
        )

        assert response.status_code == 400
        assert "branch" in str(response.data)
        assert "organization" in str(response.data)
        assert InventoryMovement.objects.count() == 0

    def test_a_retried_adjustment_with_an_idempotency_key_moves_stock_once(
        self, organization, branch
    ):
        manager = make_inventory_manager(
            username="im-adjust-retry", organization=organization, granted_branches=[branch]
        )
        product = Product.objects.create(
            organization=organization,
            name="Torch",
            sku="TORCH-1",
            price="600.00",
            cost_price="500.00",
            stock_level=0,
        )
        client = client_for(manager)
        payload = adjustment_payload(
            product=product, branch=branch, quantity=2, key="adjust-torch-1"
        )

        first = client.post(ADJUSTMENTS_URL, payload, format="json")
        second = client.post(ADJUSTMENTS_URL, payload, format="json")

        assert first.status_code == 201, first.data
        assert second.status_code == 201, second.data
        assert second.data["id"] == first.data["id"]
        assert StockAdjustment.objects.count() == 1
        assert InventoryMovement.objects.count() == 1
        assert BranchStock.objects.get(product=product, branch=branch).quantity == Decimal("2.000")


# ---------------------------------------------------------------------------
# Tenant isolation is unchanged
# ---------------------------------------------------------------------------


class TestTenantIsolation:
    def test_another_organizations_product_cannot_be_opened(
        self, organization, branch, foreign_product
    ):
        manager = make_inventory_manager(
            username="im-tenant", organization=organization, granted_branches=[branch]
        )

        response = client_for(manager).post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=foreign_product, branch=branch, quantity="1"),
            format="json",
        )

        assert response.status_code == 400
        assert "product" in response.data
        foreign_product.refresh_from_db()
        assert foreign_product.stock_level == 5
        assert InventoryMovement.objects.count() == 0

    def test_a_rival_manager_cannot_open_stock_at_our_branch(
        self, other_organization, branch, rival_user
    ):
        rival_branch = branch.__class__.objects.create(
            organization=other_organization, name="Rival Shop", code="BR-900"
        )
        product = Product.objects.create(
            organization=other_organization,
            name="Rival Item",
            sku="RIVAL-1",
            price="100.00",
            cost_price="50.00",
            stock_level=0,
        )
        UserBranchAccess.objects.create(user=rival_user, branch=rival_branch)

        response = client_for(rival_user).post(
            OPENING_STOCK_URL,
            opening_stock_payload(product=product, branch=branch, quantity="1"),
            format="json",
        )

        assert response.status_code in (400, 403)
        assert InventoryMovement.objects.filter(product=product).count() == 0

    def test_a_rival_manager_cannot_register_a_product_with_our_branch(self, branch, rival_user):
        response = client_for(rival_user).post(
            PRODUCTS_URL,
            product_payload(name="Rival Soap", opening_stock="1", branch=branch),
            format="json",
        )

        assert response.status_code in (400, 403)
        assert not Product.objects.filter(name="Rival Soap").exists()
        assert InventoryMovement.objects.count() == 0


def name_in_detail(data, needle):
    """Case-insensitive substring check across a DRF error payload."""
    return needle.lower() in str(data).lower()


def test_auto_sku_is_stable_on_opening_stock_retry(organization, branch):
    manager = make_inventory_manager(
        username="auto-sku-replay", organization=organization, granted_branches=[branch]
    )
    client = client_for(manager)
    payload = product_payload(
        name="Kasuku book", opening_stock="12", branch=branch, reference="auto-sku-retry"
    )
    payload["sku"] = ""
    payload["specifications"] = {"Pages": "48"}
    first = client.post(PRODUCTS_URL, payload, format="json")
    second = client.post(PRODUCTS_URL, payload, format="json")
    assert first.status_code == 201, first.data
    assert second.status_code == 201, second.data
    assert first.data["id"] == second.data["id"]
    assert first.data["sku"] == second.data["sku"] == "KAS-48P-0001"
    product = Product.objects.get(pk=first.data["id"])
    assert opening_balance_rows(product).count() == 1
