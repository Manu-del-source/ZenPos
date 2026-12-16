from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from modules.branches.models import CashMovement, CashSession
from modules.branches.services import open_cash_session
from modules.core.models import AuditLog
from modules.payments.models import IncomingTillTransaction, MerchantTillAccount, Payment

URL = "/api/v2/payments/"
SALES = "/api/v2/sales/"


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def merchant(organization, branch):
    return MerchantTillAccount.objects.create(
        organization=organization, branch=branch, shortcode="600123",
        environment="production", manual_confirmation_enabled=True,
    )


@pytest.fixture
def session(till, cashier):
    return open_cash_session(
        till=till, actor=cashier, opening_cash=Decimal("200.00"), request=None,
    )


@pytest.fixture
def sale_factory(cashier, product, branch, till, session):
    def create(method="MPESA"):
        response = client_for(cashier).post(SALES, {
            "payment_method": method, "branch": str(branch.pk), "till": str(till.pk),
            "items": [{"product": product.pk, "quantity": 1}],
        }, format="json")
        assert response.status_code == 201, response.data
        return response.data
    return create


def payload(sale, merchant, **overrides):
    return {
        "sale": sale["id"], "account": merchant.pk, "receipt": "QK71HLN2X9",
        "amount": sale["total_amount"], "confirmed": True, **overrides,
    }


@pytest.mark.django_db
def test_manual_confirmation_and_statement_review(
    cashier, manager, merchant, sale_factory, session, branch,
):
    sale = sale_factory()
    client = client_for(cashier)
    accounts = client.get(f"{URL}manual-accounts/", {"branch": str(branch.pk)})
    assert accounts.status_code == 200, accounts.data
    assert accounts.data["results"] == [{"id": merchant.pk, "shortcode": merchant.shortcode}]
    cash_rows = CashMovement.objects.filter(session=session).count()
    first = client.post(f"{URL}manual-confirm/", payload(sale, merchant), format="json")
    assert first.status_code == 201, first.data
    assert first.data["status"] == "COMPLETED"
    assert first.data["manual_confirmation"] is True
    assert first.data["attempts"] == []
    assert first.data["manual_reconciled_at"] is None
    payment = Payment.objects.get(pk=first.data["id"])
    assert payment.received_by == cashier
    assert payment.manual_mpesa_account == merchant
    assert CashMovement.objects.filter(session=session).count() == cash_rows

    retry = client.post(
        f"{URL}manual-confirm/", payload(sale, merchant, receipt="qk71hln2x9"), format="json",
    )
    assert retry.status_code == 200, retry.data
    assert retry.data["id"] == first.data["id"]
    assert Payment.objects.filter(sale_id=sale["id"]).count() == 1

    assert client.get(f"{URL}manual-review/").status_code == 403
    reviewer = client_for(manager)
    queue = reviewer.get(f"{URL}manual-review/")
    assert queue.status_code == 200, queue.data
    assert str(queue.data["results"][0]["id"]) == str(payment.pk)
    path = f"{URL}{payment.pk}/manual-reconcile/"
    data = {"receipt": payment.provider_reference, "amount": str(payment.amount), "confirmed": True}
    assert reviewer.post(path, {**data, "amount": "0.01"}, format="json").status_code == 400
    review = reviewer.post(path, data, format="json")
    assert review.status_code == 200, review.data
    payment.refresh_from_db()
    assert payment.manual_reconciled_by == manager
    assert payment.manual_reconciled_at is not None
    assert reviewer.get(f"{URL}manual-review/").data["results"] == []
    assert AuditLog.objects.filter(action="payment.manual_mpesa_confirmed").count() == 1
    assert AuditLog.objects.filter(action="payment.manual_mpesa_statement_reviewed").count() == 1


@pytest.mark.django_db
def test_manual_payment_requires_valid_merchant_amount_shift_and_actor(
    cashier, other_cashier, merchant, sale_factory, session, other_branch,
):
    sale = sale_factory()
    client = client_for(cashier)
    url = f"{URL}manual-confirm/"
    for changes in ({"confirmed": False}, {"amount": "0.01"}, {"receipt": "0722000000"}):
        response = client.post(url, payload(sale, merchant, **changes), format="json")
        assert response.status_code == 400, response.data
    assert client_for(other_cashier).post(
        url, payload(sale, merchant), format="json",
    ).status_code == 403
    assert client.get(f"{URL}manual-accounts/", {"branch": str(other_branch.pk)}).status_code == 403
    merchant.manual_confirmation_enabled = False
    merchant.save()
    assert client.post(url, payload(sale, merchant), format="json").status_code == 400
    merchant.manual_confirmation_enabled = True
    merchant.save()
    CashSession.objects.filter(pk=session.pk).update(status=CashSession.Status.CLOSED)
    assert client.post(url, payload(sale, merchant), format="json").status_code == 400
    assert not Payment.objects.filter(sale_id=sale["id"]).exists()


@pytest.mark.django_db
def test_receipt_cannot_be_reused_or_override_provider_payment(cashier, merchant, sale_factory):
    client = client_for(cashier)
    url = f"{URL}manual-confirm/"
    sale1 = sale_factory()
    sale2 = sale_factory()
    sale3 = sale_factory()
    assert client.post(url, payload(sale1, merchant), format="json").status_code == 201
    assert client.post(
        url, payload(sale2, merchant, receipt="qk71hln2x9"), format="json",
    ).status_code == 400
    IncomingTillTransaction.objects.create(
        account=merchant, receipt_number="QK71HLN2Y8",
        amount=Decimal(sale2["total_amount"]), transaction_time=timezone.now(),
    )
    assert client.post(
        url, payload(sale2, merchant, receipt="QK71HLN2Y8"), format="json",
    ).status_code == 400
    Payment.objects.create(
        sale_id=sale3["id"], method="MPESA", amount=sale3["total_amount"], status="PENDING",
    )
    assert client.post(
        url, payload(sale3, merchant, receipt="QK71HLN2Z7"), format="json",
    ).status_code == 400
    assert Payment.objects.filter(status="COMPLETED", method="MPESA").count() == 1


@pytest.mark.django_db
def test_manual_confirmation_of_split_remainder(cashier, merchant, sale_factory, session):
    sale = sale_factory("SPLIT")
    client = client_for(cashier)
    cash = client.post(
        URL, {"sale": sale["id"], "method": "CASH", "amount": "25.00"}, format="json",
    )
    assert cash.status_code == 201, cash.data
    count = CashMovement.objects.filter(session=session).count()
    remainder = Decimal(sale["total_amount"]) - Decimal("25.00")
    result = client.post(
        f"{URL}manual-confirm/", payload(sale, merchant, amount=str(remainder)), format="json",
    )
    assert result.status_code == 201, result.data
    assert Decimal(result.data["amount"]) == remainder
    assert CashMovement.objects.filter(session=session).count() == count
