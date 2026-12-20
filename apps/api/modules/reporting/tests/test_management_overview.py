from decimal import Decimal

import pytest
from rest_framework.test import APIClient

from modules.accounts.models import UserBranchAccess
from modules.organizations.models import BusinessUnit
from modules.payments.models import Payment
from modules.sales.models import Sale, SaleItem

pytestmark = pytest.mark.django_db
URL = "/api/v2/analytics/dashboard/"


def test_cashier_cannot_read_overview(authenticated_client):
    assert authenticated_client.get(URL).status_code == 403


def test_overview_scope_and_settlement(
    manager_client, manager, organization, branch, other_branch, product, rival_user,
):
    UserBranchAccess.objects.create(user=manager, branch=branch, is_default=True)

    def create_sale(at, code):
        unit = BusinessUnit.objects.create(
            organization=organization, branch=at, name=code, code=code, unit_type="RETAIL",
        )
        sale = Sale.objects.create(
            organization=organization, branch=at, business_unit=unit, sale_number=code,
            cashier=manager, total_amount=100, tax_amount=0, payment_method="SPLIT",
        )
        SaleItem.objects.create(
            sale=sale, product=product, quantity=1, unit_price=100, unit_cost=70, subtotal=100,
        )
        Payment.objects.create(sale=sale, method="CASH", amount=40, status="COMPLETED")
        if code != "pending":
            Payment.objects.create(sale=sale, method="MPESA", amount=60, status="COMPLETED")
        return unit

    main = create_sale(branch, "main")
    unpaid = create_sale(branch, "pending")
    hidden = create_sale(other_branch, "hidden")
    response = manager_client.get(URL)
    assert response.status_code == 200, response.data
    data = response.data
    assert data["count"] == 1
    assert data["revenue"] == Decimal("100")
    assert data["profit"] == Decimal("30")
    assert data["payments"] == {"CASH": 40, "MPESA": 60}
    assert len(data["trend"]) == 7
    assert data["trend"][-1]["amount"] == 100
    assert data["recent"][0]["sale_number"] == "main"
    assert manager_client.get(URL, {"business_unit": unpaid.pk}).data["count"] == 0
    assert manager_client.get(URL, {"business_unit": hidden.pk}).status_code == 403
    assert manager_client.get(URL, {"business_unit": "invalid"}).status_code == 400
    rival_client = APIClient()
    rival_client.force_authenticate(rival_user)
    assert rival_client.get(URL, {"business_unit": main.pk}).status_code == 403
