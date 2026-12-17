from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from modules.accounts.permissions import user_has_permission
from modules.branches.models import CashMovement, CashSession, ZReport
from modules.branches.services import open_cash_session
from modules.branches.zreports import business_date_for
from modules.payments.models import Payment
from modules.sales.models import Sale, SaleItem

pytestmark = pytest.mark.django_db

X_URL = "/api/v2/cash-sessions/x-report/"
Z_URL = "/api/v2/cash-sessions/z-report/"


def test_x_report_is_live_and_includes_open_drawer_movements(
    manager_client, organization, branch, till, cashier
):
    day = business_date_for(branch)
    session = CashSession.objects.create(
        till=till,
        organization=organization,
        branch=branch,
        opened_by=cashier,
        opening_cash=Decimal("20.00"),
    )
    CashMovement.objects.create(
        session=session,
        organization=organization,
        branch=branch,
        movement_type=CashMovement.Type.CASH_IN,
        source=CashMovement.Source.MANUAL,
        amount=Decimal("10.00"),
        reason="Float top-up",
        created_by=cashier,
    )

    response = manager_client.get(X_URL, {"branch": str(branch.pk), "date": day.isoformat()})

    assert response.status_code == 200, response.data
    assert response.data["report_type"] == "X"
    assert response.data["cash"]["opening"] == "20.00"
    assert response.data["cash"]["expected_closing"] == "30.00"
    assert response.data["cash"]["actual_closing"] == ""
    assert response.data["cash"]["shortage"] == ""
    assert response.data["cash"]["overage"] == ""


def test_z_report_finalizes_once_is_immutable_and_blocks_branch_trading(
    manager_client, manager, organization, branch, till, cashier, product
):
    assert user_has_permission(manager, "cash.review")
    day = business_date_for(branch)
    now = timezone.now()
    CashSession.objects.create(
        till=till,
        organization=organization,
        branch=branch,
        opened_by=cashier,
        status=CashSession.Status.CLOSED,
        opening_cash=Decimal("20.00"),
        expected_cash=Decimal("20.00"),
        counted_cash=Decimal("18.00"),
        cash_variance=Decimal("-2.00"),
        closed_at=now,
        closed_by=cashier,
    )
    payload = {"branch": str(branch.pk), "date": day.isoformat()}

    response = manager_client.post(Z_URL, payload, format="json")

    assert response.status_code == 201, response.data
    report = ZReport.objects.get(branch=branch, business_date=day)
    assert report.snapshot["cash"]["expected_closing"] == "20.00"
    assert report.snapshot["cash"]["actual_closing"] == "18.00"
    assert report.snapshot["cash"]["shortage"] == "2.00"
    assert manager_client.post(Z_URL, payload, format="json").status_code == 400
    with pytest.raises(TypeError, match="immutable"):
        report.snapshot = {"changed": True}
        report.save()
    with pytest.raises(TypeError, match="immutable"):
        ZReport.objects.filter(pk=report.pk).delete()
    with pytest.raises(TypeError, match="immutable"):
        ZReport.objects.bulk_update([report], ["snapshot"])

    cashier_client = APIClient()
    cashier_client.force_authenticate(user=cashier)
    sale = cashier_client.post(
        "/api/v2/sales/",
        {"payment_method": "CASH", "items": [{"product": str(product.pk), "quantity": 1}]},
        format="json",
    )
    assert sale.status_code == 400
    with pytest.raises(ValidationError, match="finalized"):
        open_cash_session(till=till, actor=cashier, opening_cash=Decimal("20.00"))


def test_finalized_z_report_blocks_voiding_a_sale_from_that_day(
    manager_client, organization, branch, till, cashier, product
):
    day = business_date_for(branch)
    session = CashSession.objects.create(
        till=till,
        organization=organization,
        branch=branch,
        opened_by=cashier,
        status=CashSession.Status.CLOSED,
        opening_cash=Decimal("0.00"),
        expected_cash=Decimal("10.00"),
        counted_cash=Decimal("10.00"),
        cash_variance=Decimal("0.00"),
        closed_at=timezone.now(),
        closed_by=cashier,
    )
    sale = Sale.objects.create(
        sale_number="Z-VOID-1",
        cashier=cashier,
        organization=organization,
        branch=branch,
        till=till,
        cash_session=session,
        total_amount=Decimal("10.00"),
        tax_amount=Decimal("0.00"),
        payment_method=Sale.PaymentMethod.CASH,
    )
    SaleItem.objects.create(
        sale=sale,
        product=product,
        quantity=1,
        unit_price=Decimal("10.00"),
        unit_cost=Decimal("5.00"),
        subtotal=Decimal("10.00"),
    )
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.CASH,
        amount=Decimal("10.00"),
        status=Payment.Status.COMPLETED,
        received_by=cashier,
    )

    finalized = manager_client.post(
        Z_URL, {"branch": str(branch.pk), "date": day.isoformat()}, format="json"
    )
    assert finalized.status_code == 201, finalized.data

    response = manager_client.post(f"/api/v2/sales/{sale.pk}/void/", {"reason": "Mistake"})

    assert response.status_code == 400, response.data
    assert "finalized" in str(response.data).lower()


def test_z_report_refuses_a_partially_paid_split_sale(
    manager_client, organization, branch, till, cashier
):
    day = business_date_for(branch)
    session = CashSession.objects.create(
        till=till,
        organization=organization,
        branch=branch,
        opened_by=cashier,
        status=CashSession.Status.CLOSED,
        opening_cash=Decimal("0.00"),
        expected_cash=Decimal("5.00"),
        counted_cash=Decimal("5.00"),
        cash_variance=Decimal("0.00"),
        closed_at=timezone.now(),
        closed_by=cashier,
    )
    sale = Sale.objects.create(
        sale_number="Z-PARTIAL-1",
        cashier=cashier,
        organization=organization,
        branch=branch,
        till=till,
        cash_session=session,
        total_amount=Decimal("10.00"),
        tax_amount=Decimal("0.00"),
        payment_method=Sale.PaymentMethod.SPLIT,
    )
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.CASH,
        amount=Decimal("5.00"),
        status=Payment.Status.COMPLETED,
        received_by=cashier,
    )

    response = manager_client.post(
        Z_URL, {"branch": str(branch.pk), "date": day.isoformat()}, format="json"
    )

    assert response.status_code == 400
    assert "Settle every sale" in str(response.data)
