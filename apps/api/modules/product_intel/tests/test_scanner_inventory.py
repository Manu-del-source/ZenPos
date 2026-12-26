from datetime import timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from modules.accounts.models import Employee
from modules.branches.models import CashSession
from modules.scanner.models import ScannerEvent, ScannerSession

pytestmark = pytest.mark.django_db

PAIR_URL = "/api/v2/scanner/inventory/pairings/"
CLAIM_URL = "/api/v2/scanner/pairings/claim/"
EVENTS_URL = "/api/v2/scanner/events/"
PENDING_URL = "/api/v2/scanner/inventory/events/pending/"


def pair_inventory(client, employee, branch, mode="STOCK_LOOKUP", operation="lookup-1"):
    response = client.post(
        PAIR_URL,
        {
            "employee": str(employee.pk),
            "branch": str(branch.pk),
            "mode": mode,
            "operation": operation,
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    return response.data


def claim(pairing):
    client = APIClient()
    response = client.post(
        CLAIM_URL,
        {"pairing_token": pairing["pairing_token"], "device_label": "Inventory phone"},
        format="json",
    )
    assert response.status_code == 201, response.data
    return response.data


def send_scan(token, barcode="4006381333931", event_id=None):
    client = APIClient()
    response = client.post(
        EVENTS_URL,
        {
            "client_event_id": str(event_id or uuid4()),
            "barcode": barcode,
            "barcode_format": "EAN_13",
        },
        format="json",
        HTTP_X_ZENPOS_SCANNER_TOKEN=token,
    )
    return response


def test_inventory_pairing_needs_no_shift_and_preserves_binding(
    inventory_client, inventory_employee, branch, scan_product
):
    assert not CashSession.objects.exists()
    pairing = pair_inventory(inventory_client, inventory_employee, branch)
    assert pairing["till"] is None
    assert pairing["cash_session"] is None
    claimed = claim(pairing)
    assert claimed["mode"] == "STOCK_LOOKUP"
    assert claimed["operation"] == "lookup-1"
    assert claimed["cash_session"] is None
    session = ScannerSession.objects.get(pk=claimed["id"])
    assert session.employee_id == inventory_employee.pk
    assert session.till_id is None
    assert session.cash_session_id is None

    event_id = uuid4()
    sent = send_scan(claimed["scanner_token"], event_id=event_id)
    assert sent.status_code == 202, sent.data
    assert sent.data["mode"] == "STOCK_LOOKUP"
    assert sent.data["operation"] == "lookup-1"
    assert sent.data["employee"] == str(inventory_employee.pk)

    pending = inventory_client.get(
        PENDING_URL,
        {
            "employee": str(inventory_employee.pk),
            "branch": str(branch.pk),
            "mode": "STOCK_LOOKUP",
            "operation": "lookup-1",
        },
    )
    assert pending.status_code == 200, pending.data
    assert [row["id"] for row in pending.data] == [sent.data["id"]]

    acked = inventory_client.post(
        f"/api/v2/scanner/events/{sent.data['id']}/ack/",
        {
            "outcome": "LOOKED_UP",
            "product": str(scan_product.pk),
            "mode": "STOCK_LOOKUP",
            "operation": "lookup-1",
        },
        format="json",
    )
    assert acked.status_code == 200, acked.data
    assert acked.data["outcome"] == "LOOKED_UP"

    replay = send_scan(claimed["scanner_token"], event_id=event_id)
    assert replay.status_code == 200
    assert replay.data["duplicate"] is True
    assert ScannerEvent.objects.count() == 1


def test_inventory_event_cannot_be_acknowledged_as_checkout(
    inventory_client, inventory_employee, branch, scan_product
):
    claimed = claim(pair_inventory(inventory_client, inventory_employee, branch))
    sent = send_scan(claimed["scanner_token"])
    assert sent.status_code == 202
    response = inventory_client.post(
        f"/api/v2/scanner/events/{sent.data['id']}/ack/",
        {
            "outcome": "ADDED",
            "product": str(scan_product.pk),
            "mode": "STOCK_LOOKUP",
            "operation": "lookup-1",
        },
        format="json",
    )
    assert response.status_code == 400
    wrong_mode = inventory_client.post(
        f"/api/v2/scanner/events/{sent.data['id']}/ack/",
        {
            "outcome": "LOOKED_UP",
            "product": str(scan_product.pk),
            "mode": "GOODS_RECEIVING",
            "operation": "lookup-1",
        },
        format="json",
    )
    assert wrong_mode.status_code == 403
    wrong_outcome = inventory_client.post(
        f"/api/v2/scanner/events/{sent.data['id']}/ack/",
        {
            "outcome": "RECEIVED",
            "product": str(scan_product.pk),
            "mode": "STOCK_LOOKUP",
            "operation": "lookup-1",
        },
        format="json",
    )
    assert wrong_outcome.status_code == 400
    assert ScannerEvent.objects.get(pk=sent.data["id"]).status == "PENDING"


def test_expired_inventory_event_cannot_be_acknowledged(
    inventory_client, inventory_employee, branch, scan_product
):
    claimed = claim(pair_inventory(inventory_client, inventory_employee, branch))
    sent = send_scan(claimed["scanner_token"])
    event = ScannerEvent.objects.get(pk=sent.data["id"])
    event.expires_at = timezone.now() - timedelta(seconds=1)
    event.save(update_fields=["expires_at", "updated_at"])

    response = inventory_client.post(
        f"/api/v2/scanner/events/{event.pk}/ack/",
        {
            "outcome": "LOOKED_UP",
            "product": str(scan_product.pk),
            "mode": "STOCK_LOOKUP",
            "operation": "lookup-1",
        },
        format="json",
    )
    assert response.status_code == 410
    event.refresh_from_db()
    assert event.status == ScannerEvent.Status.EXPIRED
    assert event.product_id is None


def test_cashier_cannot_pair_inventory_mode(api_client, cashier, branch):
    employee = Employee.objects.create(
        organization=branch.organization,
        user=cashier,
        branch=branch,
        employee_number="CASH-INT",
        first_name="Cashier",
        last_name="Only",
    )
    api_client.force_authenticate(user=cashier)
    response = api_client.post(
        PAIR_URL,
        {
            "employee": str(employee.pk),
            "branch": str(branch.pk),
            "mode": "STOCK_LOOKUP",
            "operation": "lookup-cashier",
        },
        format="json",
    )
    assert response.status_code == 403


def test_scan_event_id_cannot_be_reused_for_another_barcode_or_format(
    inventory_client, inventory_employee, branch
):
    claimed = claim(pair_inventory(inventory_client, inventory_employee, branch))
    event_id = uuid4()
    assert send_scan(claimed["scanner_token"], event_id=event_id).status_code == 202
    response = send_scan(claimed["scanner_token"], barcode="036000291452", event_id=event_id)
    assert response.status_code == 400
    # The helper defaults to EAN_13; submit the same value with another
    # explicit format directly to prove format is part of retry identity.
    client = APIClient()
    different_format = client.post(
        EVENTS_URL,
        {
            "client_event_id": str(event_id),
            "barcode": "4006381333931",
            "barcode_format": "CODE_128",
        },
        format="json",
        HTTP_X_ZENPOS_SCANNER_TOKEN=claimed["scanner_token"],
    )
    assert different_format.status_code == 400
    assert ScannerEvent.objects.count() == 1
