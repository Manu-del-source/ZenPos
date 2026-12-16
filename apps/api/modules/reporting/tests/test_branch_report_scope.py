from decimal import Decimal

from django.utils import timezone

from modules.accounts.models import UserBranchAccess, UserRole
from modules.inventory.models import BranchStock, InventoryMovement, StockTransfer
from modules.loyalty.models import LoyaltyAccount, LoyaltyLedger
from modules.payments.models import Payment
from modules.purchasing.models import PurchaseOrder, Supplier
from modules.sales.models import Sale, SaleReturn

ANALYTICS = "/api/v2/analytics/"
FINANCE = "/api/v2/finance/"


def paid_sale(branch, cashier, number, amount):
    sale = Sale.objects.create(
        sale_number=number, organization=branch.organization, branch=branch,
        cashier=cashier, total_amount=amount, tax_amount=0, payment_method="CASH",
    )
    Payment.objects.create(sale=sale, method="CASH", amount=amount, status="COMPLETED")
    return sale


def test_branch_role_without_postings_is_not_organization_wide(
    manager_client, manager, branch, other_branch
):
    UserRole.objects.filter(user=manager).update(branch=branch)
    paid_sale(branch, manager, "VISIBLE", 100)
    paid_sale(other_branch, manager, "HIDDEN", 900)
    response = manager_client.get(ANALYTICS + "branch_performance/")
    assert response.status_code == 200, response.data
    assert [str(row["branch_id"]) for row in response.data] == [str(branch.pk)]
    assert Decimal(response.data[0]["revenue"]) == Decimal("100")
    response = manager_client.get(FINANCE + "profit-and-loss/")
    assert response.status_code == 200, response.data
    assert Decimal(response.data["gross_sales"]) == Decimal("100")
    response = manager_client.get(FINANCE + "cash-position/")
    assert Decimal(response.data["cash_received"]) == Decimal("100")

    # Posting and role restrictions must intersect, not union.
    UserBranchAccess.objects.create(user=manager, branch=other_branch)
    response = manager_client.get(ANALYTICS + "branch_performance/")
    assert response.status_code == 200
    assert response.data == []


def test_branch_stock_aggregates_never_return_global_compatibility_balance(
    manager_client, manager, organization, branch, other_branch, product
):
    UserBranchAccess.objects.create(user=manager, branch=branch)
    BranchStock.objects.create(
        organization=organization, branch=branch, product=product, quantity=Decimal("2.500")
    )
    BranchStock.objects.create(
        organization=organization, branch=other_branch, product=product, quantity=Decimal("90")
    )
    response = manager_client.get(ANALYTICS + "stock_value/")
    assert response.status_code == 200, response.data
    assert Decimal(str(response.data["total"])) == Decimal("200")
    response = manager_client.get(ANALYTICS + "low_stock/")
    assert response.status_code == 200
    assert Decimal(str(response.data[0]["stock_level"])) == Decimal("2.500")
    response = manager_client.get(ANALYTICS + "inventory_status/")
    assert response.data["low_stock_count"] == 1


def test_purchasing_inventory_transfer_and_return_reports_apply_branch_scope(
    manager_client, manager, organization, branch, other_branch, product
):
    UserBranchAccess.objects.create(user=manager, branch=branch)
    supplier = Supplier.objects.create(organization=organization, name="Supplier")
    for idx, location in enumerate((branch, other_branch)):
        PurchaseOrder.objects.create(
            organization=organization, branch=location, supplier=supplier, number=f"PO-{idx}",
            status="APPROVED",
        )
        InventoryMovement.objects.create(
            organization=organization, branch=location, product=product,
            quantity=Decimal(2 if idx == 0 else 500),
            quantity_before=0, quantity_after=Decimal(2 if idx == 0 else 500),
            movement_type="PURCHASE_RECEIPT",
        )
        sale = paid_sale(location, manager, f"SCOPE-{idx}", 1000)
        SaleReturn.objects.create(
            number=f"RETURN-{idx}", organization=organization, branch=location, sale=sale,
            status="COMPLETED", reason=SaleReturn.Reason.DAMAGED,
            refund_method=SaleReturn.RefundMethod.CASH,
            refund_amount=Decimal(5 if idx == 0 else 900),
            requested_by=manager, completed_at=timezone.now(),
        )
    StockTransfer.objects.create(
        organization=organization, source_branch=branch, destination_branch=other_branch,
        number="TR-1", status="REQUESTED",
    )
    response = manager_client.get(ANALYTICS + "purchasing/")
    assert response.data["order_count"] == 1
    response = manager_client.get(ANALYTICS + "inventory_movements/")
    assert response.data[0]["count"] == 1
    assert Decimal(str(response.data[0]["qty"])) == Decimal("2")
    assert manager_client.get(ANALYTICS + "transfers/").data == []
    response = manager_client.get(ANALYTICS + "returns/")
    assert response.data["count"] == 1
    assert Decimal(str(response.data["total_amount"])) == Decimal("5")


def test_loyalty_ledger_is_branch_scoped_and_global_balance_is_withheld(
    manager_client, manager, organization, branch, other_branch, customer
):
    account, _ = LoyaltyAccount.objects.get_or_create(
        organization=organization, customer=customer, defaults={"points_balance": 999}
    )
    account.points_balance = 999
    account.save(update_fields=["points_balance"])
    for location, points in ((branch, 10), (other_branch, 500)):
        LoyaltyLedger.objects.create(
            organization=organization, branch=location, customer=customer,
            account=account, points=points, action="EARN", balance_after=points,
        )
    assert manager_client.get(ANALYTICS + "loyalty/").data["outstanding_balances"] == 999
    UserBranchAccess.objects.create(user=manager, branch=branch)
    response = manager_client.get(ANALYTICS + "loyalty/")
    assert response.status_code == 200
    assert response.data["points_earned"] == 10
    assert response.data["outstanding_balances"] is None


def test_non_platform_account_without_tenant_cannot_read_reports(manager_client, manager):
    manager.organization = None
    manager.save(update_fields=["organization"])
    assert manager_client.get(ANALYTICS + "inventory_status/").status_code == 403
    assert manager_client.get(FINANCE + "profit-and-loss/").status_code == 403


def test_finance_date_to_includes_transactions_during_the_selected_day(
    manager_client, manager, branch
):
    paid_sale(branch, manager, "SAME-DAY", 100)
    today = timezone.localdate().isoformat()
    response = manager_client.get(
        FINANCE + "profit-and-loss/", {"date_from": today, "date_to": today}
    )
    assert response.status_code == 200, response.data
    assert Decimal(response.data["gross_sales"]) == Decimal("100")
