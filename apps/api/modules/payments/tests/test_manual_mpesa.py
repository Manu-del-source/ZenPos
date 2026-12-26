import csv
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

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


@pytest.mark.django_db
def test_reference_free_manual_payment_without_account_is_idempotent_and_audited(
    cashier, sale_factory, session, branch, till, stub_provider,
):
    sale = sale_factory()
    client = client_for(cashier)
    request = {"sale": sale["id"], "amount": sale["total_amount"]}
    first = client.post(f"{URL}manual-confirm/", request, format="json")
    assert first.status_code == 201, first.data
    assert first.data["method"] == "MPESA"
    assert first.data["source"] == "MANUAL"
    assert first.data["manual_confirmation"] is True
    assert first.data["provider_reference"] == ""
    assert first.data["transaction_reference"] == ""
    assert first.data["manual_shortcode"] is None
    assert str(first.data["branch"]) == str(branch.pk)
    assert str(first.data["till"]) == str(till.pk)
    assert str(first.data["shift"]) == str(session.pk)
    assert str(first.data["received_by"]) == str(cashier.pk)
    assert first.data["created_at"]
    payment = Payment.objects.get(pk=first.data["id"])
    assert payment.manual_mpesa_account_id is None
    assert not payment.attempts.exists()
    stub_provider.initiate.assert_not_called()
    retry = client.post(f"{URL}manual-confirm/", request, format="json")
    assert retry.status_code == 200, retry.data
    assert retry.data["id"] == first.data["id"]
    assert Payment.objects.filter(sale_id=sale["id"]).count() == 1
    audit = AuditLog.objects.get(action="payment.manual_mpesa_confirmed", entity_id=payment.pk)
    assert audit.after == {
        "sale": str(sale["id"]), "receipt": "", "amount": str(payment.amount), "method": "MPESA",
        "merchant_account": None, "source": "merchant_staff_attestation",
        "payment_source": "MANUAL", "cashier": str(cashier.pk), "branch": str(branch.pk),
        "till": str(till.pk),
        "shift": str(session.pk),
    }


@pytest.mark.django_db
def test_optional_reference_can_be_attached_once_and_blank_references_do_not_collide(
    cashier, sale_factory,
):
    client = client_for(cashier)
    first_sale = sale_factory()
    second_sale = sale_factory()
    request = {"sale": first_sale["id"], "amount": first_sale["total_amount"]}
    first = client.post(f"{URL}manual-confirm/", request, format="json")
    second = client.post(f"{URL}manual-confirm/", {
        "sale": second_sale["id"], "amount": second_sale["total_amount"], "reference": "",
    }, format="json")
    assert first.status_code == second.status_code == 201
    assert first.data["id"] != second.data["id"]
    attached = client.post(f"{URL}manual-confirm/", {
        **request, "transaction_reference": "qk71hln2x9",
    }, format="json")
    assert attached.status_code == 200, attached.data
    assert attached.data["id"] == first.data["id"]
    assert attached.data["provider_reference"] == "QK71HLN2X9"
    assert client.post(f"{URL}manual-confirm/", {
        **request, "receipt": "QK71HLN2Y8",
    }, format="json").status_code == 400
    assert client.post(f"{URL}manual-confirm/", {
        "sale": second_sale["id"], "amount": second_sale["total_amount"], "receipt": "QK71HLN2X9",
    }, format="json").status_code == 400


@pytest.mark.django_db
def test_amounts_are_checked_against_balance_and_partial_manual_split_can_finish_in_cash(
    cashier, sale_factory, session,
):
    client = client_for(cashier)
    plain = sale_factory()
    for amount in ("0.01", str(Decimal(plain["total_amount"]) + Decimal("0.01"))):
        response = client.post(f"{URL}manual-confirm/", {
            "sale": plain["id"], "amount": amount,
        }, format="json")
        assert response.status_code == 400, response.data
    assert not Payment.objects.filter(sale_id=plain["id"]).exists()

    split = sale_factory("SPLIT")
    manual = client.post(f"{URL}manual-confirm/", {
        "sale": split["id"], "amount": "25.50",
    }, format="json")
    assert manual.status_code == 201, manual.data
    assert manual.data["amount"] == "25.50"
    remainder = Decimal(split["total_amount"]) - Decimal("25.50")
    assert client.post(f"{URL}manual-confirm/", {
        "sale": split["id"], "amount": str(remainder),
    }, format="json").status_code == 400
    cash = client.post(
        URL, {"sale": split["id"], "method": "CASH", "amount": str(remainder)}, format="json",
    )
    assert cash.status_code == 201, cash.data
    assert Payment.objects.filter(sale_id=split["id"], method="MPESA").count() == 1
    assert CashMovement.objects.filter(
        session=session, source=CashMovement.Source.SALE,
    ).count() == 1


@pytest.mark.django_db
def test_reference_free_review_and_end_of_shift_reconciliation_exclude_drawer_cash(
    cashier, manager, sale_factory, session, branch, organization,
):
    sale = sale_factory()
    client = client_for(cashier)
    confirmed = client.post(f"{URL}manual-confirm/", {
        "sale": sale["id"], "amount": sale["total_amount"],
    }, format="json")
    assert confirmed.status_code == 201, confirmed.data
    reviewer = client_for(manager)
    queue = reviewer.get(f"{URL}manual-review/")
    assert [row["id"] for row in queue.data["results"]] == [confirmed.data["id"]]
    assert reviewer.post(f"{URL}{confirmed.data['id']}/manual-reconcile/", {
        "amount": sale["total_amount"], "confirmed": True,
    }, format="json").status_code == 200
    assert reviewer.get(f"{URL}manual-review/").data["results"] == []
    assert not CashMovement.objects.filter(session=session).exists()
    till = client.get(f"/api/v2/tills/{session.till_id}/")
    assert till.data["open_session"]["mpesa_total"] == sale["total_amount"]
    reconciliation = reviewer.get(f"/api/v2/cash-sessions/{session.pk}/reconciliation/")
    assert reconciliation.data["mpesa_total"] == sale["total_amount"]
    assert reconciliation.data["expected_cash"] == "200.00"
    closed = client.post(f"/api/v2/cash-sessions/{session.pk}/close/", {
        "counted_cash": "200.00",
    }, format="json")
    assert closed.status_code == 200, closed.data
    assert closed.data["mpesa_total"] == sale["total_amount"]
    assert closed.data["expected_cash"] == "200.00"
    assert closed.data["cash_variance"] == "0.00"
    day = timezone.now().astimezone(ZoneInfo(organization.timezone)).date().isoformat()
    report = reviewer.get("/api/v2/cash-sessions/daily-closeout/", {
        "branch": str(branch.pk), "date": day,
    })
    assert report.status_code == 200, report.data
    assert report.data["totals"]["mpesa_total"] == sale["total_amount"]
    assert report.data["results"][0]["mpesa_total"] == sale["total_amount"]
    csv_response = client.get(f"/api/v2/cash-sessions/{session.pk}/own-closeout/")
    assert csv_response.status_code == 200
    rows = list(csv.DictReader(StringIO(b"".join(csv_response.streaming_content).decode())))
    assert rows[0]["mpesa_total"] == sale["total_amount"]
    assert rows[0]["expected_cash"] == "200.00"
