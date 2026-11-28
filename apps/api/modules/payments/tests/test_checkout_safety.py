from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from modules.payments.base import PaymentGatewayError, ProviderCallback
from modules.payments.models import Payment, WebhookEvent

from .test_mpesa_integrity import pending_mpesa_payment
from .test_payments_api import create_sale

pytestmark = pytest.mark.django_db


def test_missing_amount_is_not_payment_proof(cashier, product, stub_provider):
    sale = create_sale(cashier, product)
    payment = pending_mpesa_payment(sale)
    stub_provider.handle_callback.return_value = ProviderCallback(
        checkout_request_id="ws_RP_OK",
        success=True,
        provider_reference="RECEIPT-1",
        external_id="RECEIPT-1",
    )
    response = APIClient().post(
        "/callbacks/mpesa/callback/test-callback-secret/", {}, format="json"
    )
    assert response.status_code == 400
    payment.refresh_from_db()
    assert payment.status == Payment.Status.PENDING
    assert not WebhookEvent.objects.exists()


def test_one_shilling_mismatch_is_rejected(cashier, product, stub_provider):
    sale = create_sale(cashier, product)
    payment = pending_mpesa_payment(sale)
    stub_provider.handle_callback.return_value = ProviderCallback(
        checkout_request_id="ws_RP_OK",
        success=True,
        provider_reference="RECEIPT-1",
        external_id="RECEIPT-1",
        amount=sale.total_amount - Decimal("1"),
    )
    APIClient().post("/callbacks/mpesa/callback/test-callback-secret/", {}, format="json")
    payment.refresh_from_db()
    assert payment.status != Payment.Status.COMPLETED


def test_old_pending_payment_blocks_new_stk(authenticated_client, cashier, product, stub_provider):
    sale = create_sale(cashier, product)
    payment = pending_mpesa_payment(sale)
    Payment.objects.filter(pk=payment.pk).update(
        created_at=timezone.now() - timezone.timedelta(hours=1)
    )
    response = authenticated_client.post(
        "/api/v2/payments/",
        {"sale": str(sale.pk), "method": "MPESA", "phone": "0722000000"},
        format="json",
    )
    assert response.status_code == 400
    assert sale.payments.count() == 1
    stub_provider.initiate.assert_not_called()
    product.refresh_from_db()
    assert product.stock_level == 48


def test_lost_stk_response_remains_pending(authenticated_client, cashier, product, stub_provider):
    sale = create_sale(cashier, product)
    stub_provider.initiate.side_effect = PaymentGatewayError("Response lost", uncertain=True)
    response = authenticated_client.post(
        "/api/v2/payments/",
        {"sale": str(sale.pk), "method": "MPESA", "phone": "0722000000"},
        format="json",
    )
    assert response.status_code == 400
    payment = sale.payments.get()
    assert payment.status == Payment.Status.PENDING
    assert payment.attempts.get().status == Payment.Status.PENDING
    product.refresh_from_db()
    assert product.stock_level == 48


def test_configuration_failure_does_not_orphan_pending_payment(
    authenticated_client, cashier, product
):
    from unittest.mock import patch

    sale = create_sale(cashier, product)
    with patch(
        "modules.payments.views.get_payment_provider", side_effect=ValueError("Not configured")
    ):
        response = authenticated_client.post(
            "/api/v2/payments/",
            {"sale": str(sale.pk), "method": "MPESA", "phone": "0722000000"},
            format="json",
        )
    assert response.status_code == 400
    assert not sale.payments.exists()
    product.refresh_from_db()
    assert product.stock_level == 50


def test_stk_does_not_create_customer_profile(
    authenticated_client, cashier, product, stub_provider
):
    from modules.customers.models import Customer

    before = Customer.objects.count()
    sale = create_sale(cashier, product)
    response = authenticated_client.post(
        "/api/v2/payments/",
        {"sale": str(sale.pk), "method": "MPESA", "phone": "0722000000"},
        format="json",
    )
    assert response.status_code == 201
    assert Customer.objects.count() == before
    sale.refresh_from_db()
    assert sale.customer_id is None


def test_amount_dispute_cannot_be_automatically_queried_as_paid(cashier, product, stub_provider):
    from modules.payments.services import reconcile_pending_payment

    sale = create_sale(cashier, product)
    payment = pending_mpesa_payment(sale)
    payment.attempts.update(error="reconciliation_required: callback amount mismatch")
    stub_provider.query.return_value = {"ResultCode": 0}
    reconciled = reconcile_pending_payment(payment=payment, provider=stub_provider)
    assert reconciled.status == Payment.Status.PENDING
    stub_provider.query.assert_not_called()


def test_cash_leg_cannot_overpay_an_in_flight_stk(
    authenticated_client, cashier, product, stub_provider
):
    sale = create_sale(cashier, product)
    sale.payment_method = "SPLIT"
    sale.save()
    pending_mpesa_payment(sale)
    response = authenticated_client.post(
        "/api/v2/payments/",
        {"sale": str(sale.pk), "method": "CASH", "amount": "100.00"},
        format="json",
    )
    assert response.status_code == 400
    assert sale.payments.count() == 1


def test_query_for_wrong_checkout_request_does_not_settle(cashier, product, stub_provider):
    from modules.payments.services import reconcile_pending_payment

    payment = pending_mpesa_payment(create_sale(cashier, product))
    stub_provider.query.return_value = {"ResultCode": 0, "CheckoutRequestID": "different"}
    result = reconcile_pending_payment(payment=payment, provider=stub_provider)
    assert result.status == Payment.Status.PENDING


def test_locked_sale_status_is_rechecked_before_payment(cashier, product):
    from rest_framework.exceptions import ValidationError

    from modules.payments.views import PaymentViewSet

    sale = create_sale(cashier, product)
    sale.status = "VOIDED"
    with pytest.raises(ValidationError, match="voided"):
        PaymentViewSet()._assert_leg_affordable(sale, {})
