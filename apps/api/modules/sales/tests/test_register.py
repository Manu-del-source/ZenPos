from decimal import Decimal
from uuid import uuid4

import pytest

from modules.branches.services import open_cash_session, session_cash_totals
from modules.payments.models import Payment
from modules.sales.models import Sale

pytestmark = pytest.mark.django_db
URL = "/api/v2/sales/register/"


def test_split_retry_and_drop(authenticated_client, cashier, admin_user, branch, till, product):
    session = open_cash_session(till=till, actor=cashier, opening_cash=Decimal(0))

    def send(op, **data):
        body = dict(op=op, branch=str(branch.pk), till=str(till.pk), **data)
        return authenticated_client.post(URL, body, format="json")

    pay = {
        "ref": str(uuid4()),
        "items": [{"product": str(product.pk), "quantity": 3}],
        "cash": 100,
        "received": 120,
        "card": 100,
        "mpesa": 100,
        "confirmed": True,
    }
    assert send("pay", **{**pay, "cash": 99}).status_code == 400
    assert not Sale.objects.exists()
    response = send("pay", **pay)
    assert response.status_code == 200, response.data
    assert send("pay", **pay).data == response.data
    assert Sale.objects.count() == 1
    assert Payment.objects.count() == 3
    assert session_cash_totals(session)["net_movements"] == 100
    drop = {"ref": str(uuid4()), "amount": 50, "reason": "Safe", "password": "test-password-1"}
    assert send("drop", manager=cashier.username, **drop).status_code == 403
    for _ in range(2):
        assert send("drop", manager=admin_user.username, **drop).status_code == 200
    assert session_cash_totals(session)["net_movements"] == 50


def test_receipt_scope_and_duplicate_refund(
    authenticated_client, cashier, admin_user, branch, till, product
):
    session = open_cash_session(till=till, actor=cashier, opening_cash=Decimal(0))

    def send(op, **data):
        body = dict(op=op, branch=str(branch.pk), till=str(till.pk), **data)
        return authenticated_client.post(URL, body, format="json")

    pay = send(
        "pay",
        ref=str(uuid4()),
        items=[{"product": str(product.pk), "quantity": 2}],
        cash=200,
        received=200,
    )
    code = pay.data["sale_number"]
    snapshot = send("receipt", term=code).data["items"]
    args = {
        "term": code,
        "snapshot": snapshot,
        "qty": {snapshot[0]["id"]: 1},
        "restock": True,
        "manager": admin_user.username,
        "password": "test-password-1",
    }
    assert send("return", **args).data["refund"] == "100.00"
    assert send("return", **args).status_code == 400
    assert session_cash_totals(session)["net_movements"] == 100


def test_member_redemption_and_reversal(
    authenticated_client, cashier, admin_user, branch, till, product, customer
):
    from modules.loyalty.models import LoyaltyAccount, LoyaltyRule

    org = branch.organization
    LoyaltyRule.objects.create(organization=org, amount=100, points=1)
    account = LoyaltyAccount.objects.create(organization=org, customer=customer, points_balance=15)
    open_cash_session(till=till, actor=cashier, opening_cash=Decimal(0))

    def send(op, **data):
        return authenticated_client.post(
            URL, {"op": op, "branch": str(branch.pk), "till": str(till.pk), **data}, format="json"
        )

    auth = {"manager": admin_user.username, "password": "test-password-1"}
    payload = {
        "ref": str(uuid4()),
        "customer": customer.pk,
        "items": [{"product": str(product.pk), "quantity": 2}],
        "cash": 190,
        "received": 200,
        "points": 10,
        **auth,
    }
    response = send("pay", **payload)
    assert response.status_code == 200, response.data
    assert send("pay", **payload).data == response.data
    account.refresh_from_db()
    assert account.points_balance == 6
    code = response.data["sale_number"]
    snapshot = send("receipt", term=code).data["items"]
    for quantity, status in [(1, 400), (2, 200)]:
        result = send(
            "return",
            term=code,
            snapshot=snapshot,
            qty={snapshot[0]["id"]: quantity},
            restock=True,
            **auth,
        )
        assert result.status_code == status, result.data
    assert result.data["refund"] == "190.00"
    account.refresh_from_db()
    assert account.points_balance == 15
