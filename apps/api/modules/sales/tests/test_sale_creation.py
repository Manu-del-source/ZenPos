from decimal import Decimal

import pytest

from modules.catalog.models import TaxRate, Unit
from modules.inventory.models import BranchStock, InventoryMovement, StockAdjustment
from modules.organizations.models import BusinessUnit, Organization
from modules.sales.models import (
    RestaurantMenuEntry,
    RestaurantOrder,
    RestaurantTable,
    Sale,
    SaleItem,
)

SALES_URL = "/api/v2/sales/"


def sale_payload(product, *, sale_number="SALE-1", quantity=2, total_hint=None):
    """The client supplies only what a till knows: the product and the quantity.

    Every monetary value is computed by the server. ``total_hint`` exercises the
    mismatch-detection path, where a client total is a hint, never truth.
    """
    payload = {
        "sale_number": sale_number,
        "payment_method": "CASH",
        "items": [
            {
                "product": product.id,
                "quantity": quantity,
            }
        ],
    }
    if total_hint is not None:
        payload["total_amount"] = total_hint
    return payload


def other_organization_sale(user, *, sale_number="RIVAL-1", total="999.00"):
    return Sale.objects.create(
        sale_number=sale_number,
        cashier=user,
        total_amount=total,
        tax_amount="0.00",
        payment_method=Sale.PaymentMethod.CASH,
    )


@pytest.fixture
def accountant_client(api_client, make_user):
    """An ACCOUNTANT holds reports.view but not sales.create."""
    user = make_user("accountant1", role="ACCOUNTANT")
    api_client.force_authenticate(user=user)
    return api_client


@pytest.mark.django_db
class TestSaleCreation:
    def test_fractional_quantity_is_priced_and_recorded_as_decimal(
        self, authenticated_client, product, organization, branch
    ):
        unit = Unit.objects.create(
            organization=organization, name="Kilogram", abbreviation="kg", allows_fraction=True
        )
        product.unit = unit
        product.price = Decimal("250.00")
        product.save()

        response = authenticated_client.post(
            SALES_URL,
            sale_payload(product, quantity="1.250") | {"branch": str(branch.pk)},
            format="json",
        )

        assert response.status_code == 201, response.data
        item = SaleItem.objects.get()
        assert item.quantity == Decimal("1.250")
        assert item.unit_abbreviation == "kg"
        assert item.subtotal + item.tax_amount == Decimal("312.50")
        movement = InventoryMovement.objects.get(reference_type="sale")
        assert movement.quantity == Decimal("-1.250")
        assert BranchStock.objects.get(branch=branch, product=product).quantity == Decimal("48.750")

    def test_fractional_quantity_is_rejected_for_whole_unit_product(
        self, authenticated_client, product
    ):
        response = authenticated_client.post(
            SALES_URL, sale_payload(product, quantity="0.500"), format="json"
        )

        assert response.status_code == 400
        assert "items" in response.data

    def test_completed_sale_deducts_stock_and_records_a_movement(
        self, authenticated_client, product, cashier
    ):
        response = authenticated_client.post(SALES_URL, sale_payload(product), format="json")

        assert response.status_code == 201, response.data

        product.refresh_from_db()
        assert product.stock_level == 48

        sale = Sale.objects.get()
        assert sale.items.count() == 1

        movement = StockAdjustment.objects.get()
        assert movement.quantity == -2
        assert movement.product_id == product.id
        assert movement.notes == f"Sale {sale.sale_number}"

    def test_sale_uses_the_only_active_business_unit_and_tags_stock_movement(
        self, authenticated_client, product, branch
    ):
        unit = branch.business_units.get(code="retail")
        response = authenticated_client.post(SALES_URL, sale_payload(product), format="json")

        assert response.status_code == 201, response.data
        sale = Sale.objects.get()
        assert sale.business_unit_id == unit.pk
        movement = InventoryMovement.objects.get(reference_type="sale", reference_id=str(sale.pk))
        assert movement.business_unit_id == unit.pk

    def test_multi_unit_branch_requires_explicit_department(
        self, authenticated_client, product, organization, branch
    ):
        organization.business_type = Organization.BusinessType.HYBRID
        organization.save(update_fields=["business_type", "updated_at"])
        restaurant = BusinessUnit.objects.create(
            organization=organization,
            branch=branch,
            name="Restaurant",
            code="restaurant",
            unit_type=BusinessUnit.UnitType.RESTAURANT,
        )

        missing = authenticated_client.post(SALES_URL, sale_payload(product), format="json")
        assert missing.status_code == 400
        assert "business_unit" in missing.data
        assert Sale.objects.count() == 0

        payload = sale_payload(product, sale_number="SALE-RESTAURANT") | {
            "business_unit": str(restaurant.pk)
        }
        response = authenticated_client.post(SALES_URL, payload, format="json")
        assert response.status_code == 201, response.data
        sale = Sale.objects.get()
        assert sale.business_unit_id == restaurant.pk
        movement = InventoryMovement.objects.get(reference_type="sale", reference_id=str(sale.pk))
        assert movement.business_unit_id == restaurant.pk

        retail = branch.business_units.get(code="retail")
        retail_payload = sale_payload(product, sale_number="SALE-RETAIL") | {
            "business_unit": str(retail.pk)
        }
        retail_response = authenticated_client.post(SALES_URL, retail_payload, format="json")
        assert retail_response.status_code == 201, retail_response.data

        # Both departments consume the same branch/product balance. They do
        # not get duplicate BranchStock rows or separate copies of inventory.
        product.refresh_from_db()
        assert product.stock_level == 46
        assert BranchStock.objects.filter(branch=branch, product=product).count() == 1
        assert BranchStock.objects.get(branch=branch, product=product).quantity == Decimal("46")
        assert set(
            InventoryMovement.objects.filter(reference_type="sale").values_list(
                "business_unit_id", flat=True
            )
        ) == {restaurant.pk, retail.pk}

    def test_insufficient_stock_rejects_and_persists_nothing(self, authenticated_client, product):
        response = authenticated_client.post(
            SALES_URL,
            sale_payload(product, quantity=999),
            format="json",
        )

        assert response.status_code == 400
        assert Sale.objects.count() == 0
        assert StockAdjustment.objects.count() == 0

        product.refresh_from_db()
        assert product.stock_level == 50

    def test_cashier_comes_from_the_session_not_the_request_body(
        self, authenticated_client, product, cashier, other_cashier
    ):
        payload = sale_payload(product)
        payload["cashier"] = other_cashier.id

        response = authenticated_client.post(SALES_URL, payload, format="json")

        assert response.status_code == 201, response.data
        # A caller must not be able to attribute a sale to somebody else.
        assert Sale.objects.get().cashier_id == cashier.id

    def test_mpesa_sale_reserves_stock_until_payment_result(self, authenticated_client, product):
        response = authenticated_client.post(
            SALES_URL,
            sale_payload(product, sale_number="SALE-MPESA", quantity=1)
            | {"payment_method": "MPESA"},
            format="json",
        )

        assert response.status_code == 201, response.data
        assert Sale.objects.count() == 1
        product.refresh_from_db()
        assert product.stock_level == 49

    def test_non_stocked_product_does_not_consume_inventory(
        self, authenticated_client, make_product
    ):
        service = make_product(
            name="Delivery service",
            price="500.00",
            cost_price="0.00",
            stock_level=0,
            track_inventory=False,
        )
        response = authenticated_client.post(
            SALES_URL,
            sale_payload(service, sale_number="SALE-SERVICE", quantity=1),
            format="json",
        )

        assert response.status_code == 201, response.data
        service.refresh_from_db()
        assert service.stock_level == 0
        assert StockAdjustment.objects.count() == 0

    def test_empty_item_list_is_rejected(self, authenticated_client):
        payload = {
            "sale_number": "SALE-EMPTY",
            "payment_method": "CASH",
            "items": [],
        }

        response = authenticated_client.post(SALES_URL, payload, format="json")

        assert response.status_code == 400
        assert Sale.objects.count() == 0

    def test_anonymous_request_is_rejected(self, api_client, product):
        response = api_client.post(SALES_URL, sale_payload(product), format="json")

        assert response.status_code in (401, 403)
        assert Sale.objects.count() == 0

    def test_a_supervisor_can_also_complete_a_sale(self, supervisor_client, product):
        response = supervisor_client.post(SALES_URL, sale_payload(product), format="json")

        assert response.status_code == 201, response.data


@pytest.mark.django_db
class TestServerComputedMoney:
    """The server owns every monetary value on a sale.

    A client that can set a total can set any total, so the serializer resolves
    price, cost and tax from the catalogue and treats a client total as a
    mismatch hint (see docs/plans/phase-5-payments-receipts-audit.md).
    """

    def test_money_is_resolved_from_the_product(self, authenticated_client, product):
        # The fixture product: price 100.00, cost 80.00, no tax band.
        response = authenticated_client.post(SALES_URL, sale_payload(product), format="json")

        assert response.status_code == 201, response.data

        sale = Sale.objects.get()
        assert sale.total_amount == Decimal("200.00")
        assert sale.tax_amount == Decimal("0.00")
        assert sale.discount_amount == Decimal("0.00")

        item = SaleItem.objects.get()
        assert item.unit_price == Decimal("100.00")
        assert item.unit_cost == Decimal("80.00")
        assert item.subtotal == Decimal("200.00")
        assert item.tax_amount == Decimal("0.00")

    def test_inclusive_tax_is_carved_out_of_the_listed_price(
        self, authenticated_client, organization, make_product
    ):
        vat = TaxRate.objects.create(
            organization=organization, name="VAT", rate=Decimal("16.00"), is_inclusive=True
        )
        product = make_product(price=Decimal("116.00"), tax_rate=vat)

        response = authenticated_client.post(
            SALES_URL, sale_payload(product, sale_number="SALE-VAT-IN", quantity=1), format="json"
        )

        assert response.status_code == 201, response.data

        # The customer pays 116.00; 16.00 of that is VAT and 100.00 is net.
        sale = Sale.objects.get()
        assert sale.total_amount == Decimal("116.00")
        assert sale.tax_amount == Decimal("16.00")

        item = sale.items.get()
        assert item.subtotal == Decimal("100.00")
        assert item.tax_amount == Decimal("16.00")
        assert item.tax_rate_name == "VAT"
        assert item.tax_rate_percent == Decimal("16.00")

    def test_exclusive_tax_is_added_on_top(self, authenticated_client, organization, make_product):
        vat = TaxRate.objects.create(
            organization=organization, name="VAT", rate=Decimal("16.00"), is_inclusive=False
        )
        product = make_product(price=Decimal("100.00"), tax_rate=vat)

        response = authenticated_client.post(
            SALES_URL, sale_payload(product, sale_number="SALE-VAT-EX", quantity=1), format="json"
        )

        assert response.status_code == 201, response.data

        sale = Sale.objects.get()
        assert sale.total_amount == Decimal("116.00")
        assert sale.tax_amount == Decimal("16.00")
        assert sale.items.get().subtotal == Decimal("100.00")

    def test_lines_are_rounded_independently_without_drift(
        self, authenticated_client, organization, make_product
    ):
        vat = TaxRate.objects.create(
            organization=organization, name="VAT", rate=Decimal("16.00"), is_inclusive=True
        )
        product = make_product(price=Decimal("33.33"), tax_rate=vat)

        response = authenticated_client.post(
            SALES_URL, sale_payload(product, quantity=3, sale_number="SALE-ROUND"), format="json"
        )

        assert response.status_code == 201, response.data

        sale = Sale.objects.get()
        # One line of 3 units: gross 99.99, VAT carved out rounds to 13.79.
        assert sale.total_amount == Decimal("99.99")
        assert sale.tax_amount == Decimal("13.79")
        item = sale.items.get()
        assert item.subtotal + item.tax_amount == sale.total_amount

    def test_a_client_total_that_disagrees_is_rejected(self, authenticated_client, product):
        response = authenticated_client.post(
            SALES_URL, sale_payload(product, total_hint="999.00"), format="json"
        )

        assert response.status_code == 400
        assert "200.00" in str(response.data)
        assert Sale.objects.count() == 0
        assert StockAdjustment.objects.count() == 0

        product.refresh_from_db()
        assert product.stock_level == 50

    def test_a_total_hint_within_tolerance_is_accepted_but_not_stored(
        self, authenticated_client, product
    ):
        response = authenticated_client.post(
            SALES_URL, sale_payload(product, total_hint="200.01"), format="json"
        )

        assert response.status_code == 201, response.data
        # The server's figure is stored, not the client's.
        assert Sale.objects.get().total_amount == Decimal("200.00")

    def test_a_garbage_total_hint_is_rejected(self, authenticated_client, product):
        response = authenticated_client.post(
            SALES_URL, sale_payload(product, total_hint="not-a-number"), format="json"
        )

        assert response.status_code == 400
        assert Sale.objects.count() == 0

    def test_client_sent_line_money_is_ignored(self, authenticated_client, product):
        payload = sale_payload(product)
        payload["items"][0].update({"unit_price": "1.00", "subtotal": "1.00"})
        payload["tax_amount"] = "77.00"

        response = authenticated_client.post(SALES_URL, payload, format="json")

        assert response.status_code == 201, response.data
        assert Sale.objects.get().total_amount == Decimal("200.00")
        item = SaleItem.objects.get()
        assert item.unit_price == Decimal("100.00")
        assert item.subtotal == Decimal("200.00")

    def test_zero_and_negative_quantities_are_rejected(self, authenticated_client, product):
        for quantity in (0, -2):
            response = authenticated_client.post(
                SALES_URL,
                sale_payload(product, quantity=quantity, sale_number=f"SALE-Q{quantity}"),
                format="json",
            )
            assert response.status_code == 400, quantity

        assert Sale.objects.count() == 0


@pytest.mark.django_db
class TestSalePermissions:
    def test_an_accountant_cannot_create_a_sale(self, accountant_client, product):
        response = accountant_client.post(SALES_URL, sale_payload(product), format="json")

        assert response.status_code == 403
        assert Sale.objects.count() == 0

    def test_an_accountant_can_read_the_sales_they_reconcile(self, accountant_client, product):
        response = accountant_client.get(SALES_URL)

        assert response.status_code == 200


@pytest.mark.django_db
class TestSalesAreAppendOnly:
    """A completed sale is a financial record, not an editable document."""

    def test_a_completed_sale_cannot_be_edited(self, authenticated_client, product):
        created = authenticated_client.post(SALES_URL, sale_payload(product), format="json")

        response = authenticated_client.patch(
            f"{SALES_URL}{created.data['id']}/", {"total_amount": "1.00"}, format="json"
        )

        assert response.status_code == 405
        assert Sale.objects.get().total_amount == Decimal("200.00")

    def test_a_completed_sale_cannot_be_deleted(self, authenticated_client, product):
        created = authenticated_client.post(SALES_URL, sale_payload(product), format="json")

        response = authenticated_client.delete(f"{SALES_URL}{created.data['id']}/")

        assert response.status_code == 405
        assert Sale.objects.count() == 1


@pytest.mark.django_db
class TestSalesTenantBoundary:
    def test_another_organizations_product_cannot_be_sold(
        self, authenticated_client, foreign_product
    ):
        response = authenticated_client.post(
            SALES_URL, sale_payload(foreign_product), format="json"
        )

        assert response.status_code == 400
        assert Sale.objects.count() == 0

        foreign_product.refresh_from_db()
        assert foreign_product.stock_level == 5

    def test_a_sale_cannot_mix_organizations(self, authenticated_client, product, foreign_product):
        payload = sale_payload(product)
        payload["items"].append({"product": foreign_product.id, "quantity": 1})

        response = authenticated_client.post(SALES_URL, payload, format="json")

        assert response.status_code == 400
        assert Sale.objects.count() == 0

    def test_another_organizations_sales_are_invisible(self, authenticated_client, rival_user):
        other_organization_sale(rival_user)

        response = authenticated_client.get(SALES_URL)

        assert response.data["count"] == 0


@pytest.mark.django_db
class TestSalesReport:
    def test_report_totals_reflect_completed_sales(
        self, authenticated_client, admin_client, product
    ):
        authenticated_client.post(SALES_URL, sale_payload(product), format="json")

        response = admin_client.get(f"{SALES_URL}reports/?range=today")

        assert response.status_code == 200, response.data
        assert response.data["total_sales"] == 1
        assert float(response.data["total_revenue"]) == 200.0
        assert response.data["top_products"][0]["product__name"] == product.name

    def test_report_requires_reports_view(self, authenticated_client, product):
        response = authenticated_client.get(f"{SALES_URL}reports/?range=today")

        assert response.status_code == 403

    def test_report_excludes_another_organizations_sales(self, manager_client, rival_user):
        other_organization_sale(rival_user)

        response = manager_client.get(f"{SALES_URL}reports/?range=today")

        assert response.status_code == 200, response.data
        assert response.data["total_sales"] == 0
        assert float(response.data["total_revenue"]) == 0.0


@pytest.mark.django_db
def test_cash_tender_must_cover_server_total(authenticated_client, product):
    response = authenticated_client.post(
        "/api/v2/sales/",
        {
            "payment_method": "CASH",
            "cash_received": "1.00",
            "items": [{"product": str(product.pk), "quantity": 1}],
        },
        format="json",
    )
    assert response.status_code == 400
    assert "cash_received" in response.data
    product.refresh_from_db()
    assert product.stock_level == 50


@pytest.mark.django_db
def test_sufficient_cash_tender_saves_sale(authenticated_client, product):
    response = authenticated_client.post(
        "/api/v2/sales/",
        {
            "payment_method": "CASH",
            "cash_received": "150.00",
            "items": [{"product": str(product.pk), "quantity": 1}],
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    assert response.data["payments"][0]["status"] == "COMPLETED"


ORDERS_URL = "/api/v2/restaurant-orders/"


@pytest.fixture
def restaurant_unit(organization, branch, product):
    unit = BusinessUnit.objects.create(
        organization=organization,
        branch=branch,
        name="Restaurant",
        code="restaurant-orders-test",
        unit_type=BusinessUnit.UnitType.RESTAURANT,
    )
    RestaurantTable.objects.create(business_unit=unit, name="Table 4", capacity=4)
    RestaurantMenuEntry.objects.create(business_unit=unit, product=product)
    return unit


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
    @pytest.fixture(autouse=True)
    def enable_restaurant_business(self, organization):
        # Restaurant orders are only available to restaurant/hybrid tenants.
        # Keep the existing lifecycle tests in a business with both departments.
        organization.business_type = Organization.BusinessType.HYBRID
        organization.save(update_fields=["business_type"])

    def test_create_order_prices_from_shared_catalogue_without_deducting_stock(
        self, manager_client, branch, restaurant_unit, product
    ):
        response = manager_client.post(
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
        self, manager_client, branch, restaurant_unit, product
    ):
        payload = order_payload(branch, restaurant_unit, product)
        payload["client_reference"] = "waiter-device-order-001"

        first = manager_client.post(ORDERS_URL, payload, format="json")
        retry = manager_client.post(ORDERS_URL, payload, format="json")

        assert first.status_code == 201, first.data
        assert retry.status_code == 200, retry.data
        assert retry.data["id"] == first.data["id"]
        assert RestaurantOrder.objects.count() == 1
        assert RestaurantOrder.objects.get().items.count() == 1

    def test_dine_in_without_table_reference(
        self, manager_client, branch, restaurant_unit, product
    ):
        payload = order_payload(branch, restaurant_unit, product, table_reference="")
        response = manager_client.post(ORDERS_URL, payload, format="json")

        assert response.status_code == 201
        assert response.data["table"] is None
        assert response.data["table_reference"] == ""
        assert RestaurantOrder.objects.count() == 1

    def test_dine_in_rejects_unknown_table_reference(
        self, manager_client, branch, restaurant_unit, product
    ):
        payload = order_payload(branch, restaurant_unit, product, table_reference="Missing")
        response = manager_client.post(ORDERS_URL, payload, format="json")

        assert response.status_code == 400
        assert "table_reference" in response.data
        assert RestaurantOrder.objects.count() == 0

    def test_takeaway_rejects_table_reference(
        self, manager_client, branch, restaurant_unit, product
    ):
        payload = order_payload(
            branch,
            restaurant_unit,
            product,
            order_type="TAKEAWAY",
            table_reference="Table 4",
        )
        response = manager_client.post(ORDERS_URL, payload, format="json")

        assert response.status_code == 400
        assert "table_reference" in response.data
        assert RestaurantOrder.objects.count() == 0

    def test_order_lifecycle_rejects_invalid_transitions(
        self, manager_client, branch, restaurant_unit, product
    ):
        created = manager_client.post(
            ORDERS_URL,
            order_payload(branch, restaurant_unit, product),
            format="json",
        )
        assert created.status_code == 201, created.data
        order_id = created.data["id"]

        invalid = manager_client.post(f"{ORDERS_URL}{order_id}/ready/", {}, format="json")
        assert invalid.status_code == 400
        assert RestaurantOrder.objects.get(pk=order_id).status == RestaurantOrder.Status.OPEN

        sent = manager_client.post(f"{ORDERS_URL}{order_id}/send/", {}, format="json")
        assert sent.status_code == 200, sent.data
        ready = manager_client.post(f"{ORDERS_URL}{order_id}/ready/", {}, format="json")
        assert ready.status_code == 200, ready.data
        served = manager_client.post(f"{ORDERS_URL}{order_id}/serve/", {}, format="json")
        assert served.status_code == 200, served.data
        assert RestaurantOrder.objects.get(pk=order_id).status == RestaurantOrder.Status.SERVED

        cannot_cancel = manager_client.post(
            f"{ORDERS_URL}{order_id}/cancel/", {"reason": "Too late"}, format="json"
        )
        assert cannot_cancel.status_code == 400
        assert RestaurantOrder.objects.get(pk=order_id).status == RestaurantOrder.Status.SERVED

    def test_takeaway_order_can_be_created_without_a_table(
        self, manager_client, branch, restaurant_unit, product
    ):
        response = manager_client.post(
            ORDERS_URL,
            order_payload(
                branch,
                restaurant_unit,
                product,
                order_type="TAKEAWAY",
                table_reference="",
            ),
            format="json",
        )

        assert response.status_code == 201, response.data
        assert response.data["order_type"] == "TAKEAWAY"
        assert response.data["table_reference"] == ""

    def test_non_restaurant_business_unit_is_rejected(self, manager_client, branch, product):
        retail = branch.business_units.get(unit_type=BusinessUnit.UnitType.RETAIL)
        response = manager_client.post(
            ORDERS_URL,
            order_payload(branch, retail, product),
            format="json",
        )

        assert response.status_code == 400
        assert "business_unit" in response.data
        assert RestaurantOrder.objects.count() == 0

    def test_another_organizations_product_cannot_be_added(
        self, manager_client, branch, restaurant_unit, foreign_product
    ):
        response = manager_client.post(
            ORDERS_URL,
            order_payload(branch, restaurant_unit, foreign_product),
            format="json",
        )

        assert response.status_code == 400
        assert "items" in response.data
        assert RestaurantOrder.objects.count() == 0

    def test_order_list_is_tenant_scoped(self, manager_client, rival_user):
        response = manager_client.get(ORDERS_URL)
        assert response.status_code == 200
        assert response.data["count"] == 0
