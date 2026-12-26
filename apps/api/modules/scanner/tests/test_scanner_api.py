"""Mobile barcode scanner: pairing, delivery, isolation and revocation.

The transport under test is the deployed one (short authenticated HTTPS
polling — there is no WebSocket layer in this deployment). These tests act
as both ends of it: a phone client carrying only a scanner-session token,
and the cashier terminal client carrying its normal JWT.
"""

import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from modules.accounts.models import UserBranchAccess, UserRole
from modules.branches.models import CashSession, Till
from modules.branches.services import open_cash_session
from modules.core.models import AuditLog
from modules.scanner.models import ScannerEvent, ScannerPairing, ScannerSession

PAIRINGS_URL = "/api/v2/scanner/pairings/"
CLAIM_URL = "/api/v2/scanner/pairings/claim/"
SESSIONS_URL = "/api/v2/scanner/sessions/"
EVENTS_URL = "/api/v2/scanner/events/"
PENDING_URL = "/api/v2/scanner/events/pending/"
PHONE_SESSION_URL = "/api/v2/scanner/session/"


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def open_shift(cashier, till):
    return open_cash_session(
        till=till, actor=cashier, opening_cash=Decimal("1000.00")
    )


def create_pairing(terminal, branch, till, cash_session):
    return terminal.post(
        PAIRINGS_URL,
        {
            "branch": str(branch.pk),
            "till": str(till.pk),
            "cash_session": str(cash_session.pk),
        },
        format="json",
    )


def claim(api_client, token, device_label="Cashier phone"):
    return api_client.post(
        CLAIM_URL,
        {"pairing_token": token, "device_label": device_label},
        format="json",
    )


def phone_client(scanner_token):
    client = APIClient()
    client.credentials(HTTP_X_ZENPOS_SCANNER_TOKEN=scanner_token)
    return client


def scan(phone, barcode="111111", barcode_format="CODE_128", event_id=None):
    return phone.post(
        EVENTS_URL,
        {
            "client_event_id": str(event_id or uuid.uuid4()),
            "barcode": barcode,
            "barcode_format": barcode_format,
        },
        format="json",
    )


@pytest.fixture
def terminal(authenticated_client):
    return authenticated_client


@pytest.fixture
def shift(cashier, till):
    return open_shift(cashier, till)


@pytest.fixture
def paired(terminal, api_client, branch, till, shift):
    """A claimed phone bound to the cashier's open shift at Till 1."""
    created = create_pairing(terminal, branch, till, shift)
    assert created.status_code == 201, created.data
    claimed = claim(api_client, created.data["pairing_token"])
    assert claimed.status_code == 201, claimed.data
    return {
        "terminal": terminal,
        "phone": phone_client(claimed.data["scanner_token"]),
        "scanner_token": claimed.data["scanner_token"],
        "session": ScannerSession.objects.get(pk=claimed.data["id"]),
        "pairing_token": created.data["pairing_token"],
        "shift": shift,
    }


def pending_params(shift, till):
    return {"till": str(till.pk), "cash_session": str(shift.pk)}


@pytest.mark.django_db
class TestPairing:
    def test_successful_pairing_binds_all_scopes_and_stores_only_a_hash(
        self, terminal, api_client, branch, till, shift, cashier
    ):
        created = create_pairing(terminal, branch, till, shift)
        assert created.status_code == 201, created.data
        raw = created.data["pairing_token"]
        assert raw.startswith("zp_pair_")
        assert raw in created.data["pairing_path"]
        assert "scanner_token" not in created.data

        pairing = ScannerPairing.objects.get(pk=created.data["id"])
        assert pairing.token_hash != raw
        assert len(pairing.token_hash) == 64
        assert pairing.organization_id == branch.organization_id
        assert pairing.branch_id == branch.pk
        assert pairing.till_id == till.pk
        assert pairing.cash_session_id == shift.pk
        assert pairing.cashier_id == cashier.pk

        claimed = claim(api_client, raw, device_label="  Pixel 8  ")
        assert claimed.status_code == 201, claimed.data
        assert claimed.data["scanner_token"].startswith("zp_scan_")
        assert claimed.data["till_name"] == till.name
        assert claimed.data["device_label"] == "Pixel 8"
        pairing.refresh_from_db()
        assert pairing.status == ScannerPairing.Status.CLAIMED
        assert pairing.session.token_hash != claimed.data["scanner_token"]
        assert AuditLog.objects.filter(action="scanner.paired").exists()
        # The raw token must not be stored anywhere on the pairing row.
        assert raw not in (pairing.token_hash or "")

    def test_pairing_token_is_single_use(self, terminal, api_client, branch, till, shift):
        raw = create_pairing(terminal, branch, till, shift).data["pairing_token"]
        assert claim(api_client, raw).status_code == 201
        replay = claim(api_client, raw)
        assert replay.status_code == 400
        assert ScannerSession.objects.count() == 1

    def test_expired_pairing_token_is_rejected(
        self, terminal, api_client, branch, till, shift
    ):
        created = create_pairing(terminal, branch, till, shift)
        ScannerPairing.objects.filter(pk=created.data["id"]).update(
            expires_at=timezone.now() - timezone.timedelta(minutes=1)
        )
        response = claim(api_client, created.data["pairing_token"])
        assert response.status_code == 400
        assert ScannerPairing.objects.get(pk=created.data["id"]).status == (
            ScannerPairing.Status.EXPIRED
        )
        assert not ScannerSession.objects.exists()

    def test_invalid_pairing_token_gets_the_same_answer_as_expired(
        self, terminal, api_client
    ):
        response = claim(api_client, "zp_pair_does-not-exist")
        assert response.status_code == 400
        assert response.data["detail"] == "Pairing code is invalid or expired."

    def test_regenerating_revokes_the_previous_pending_pairing(
        self, terminal, api_client, branch, till, shift
    ):
        first = create_pairing(terminal, branch, till, shift).data
        second = create_pairing(terminal, branch, till, shift).data
        assert ScannerPairing.objects.get(pk=first["id"]).status == (
            ScannerPairing.Status.REVOKED
        )
        assert claim(api_client, first["pairing_token"]).status_code == 400
        assert claim(api_client, second["pairing_token"]).status_code == 201

    def test_new_pairing_replaces_the_previous_phone(
        self, terminal, api_client, branch, till, shift, paired
    ):
        old_phone = paired["phone"]
        created = create_pairing(terminal, branch, till, shift)
        assert created.status_code == 201
        assert claim(api_client, created.data["pairing_token"]).status_code == 201
        assert ScannerSession.objects.filter(status="ACTIVE").count() == 1
        # The replaced phone is dead immediately.
        assert old_phone.get(PHONE_SESSION_URL).status_code == 401

    def test_pairing_requires_an_open_shift_owned_by_the_cashier(
        self, terminal, branch, till, cashier, other_cashier
    ):
        closed = CashSession.objects.create(
            till=till,
            organization=branch.organization,
            branch=branch,
            opened_by=cashier,
            status=CashSession.Status.CLOSED,
            opening_cash=Decimal("0.00"),
        )
        assert create_pairing(terminal, branch, till, closed).status_code == 403

        other_shift = CashSession.objects.create(
            till=till,
            organization=branch.organization,
            branch=branch,
            opened_by=other_cashier,
            status=CashSession.Status.OPEN,
            opening_cash=Decimal("0.00"),
        )
        assert create_pairing(terminal, branch, till, other_shift).status_code == 403

    def test_pairing_requires_the_sales_permission(
        self, api_client, make_user, branch, till, cashier
    ):
        accountant = make_user("acct-scanner", role="ACCOUNTANT")
        UserBranchAccess.objects.create(user=accountant, branch=branch)
        shift = open_shift(cashier, till)
        response = create_pairing(client_for(accountant), branch, till, shift)
        assert response.status_code == 403

    def test_anonymous_pairing_is_rejected(self, api_client, branch, till, shift):
        assert create_pairing(api_client, branch, till, shift).status_code in (401, 403)

    def test_claim_is_rate_limited(self, api_client):
        statuses = [
            claim(api_client, f"zp_pair_guess-{index}").status_code for index in range(15)
        ]
        assert 429 in statuses

    def test_cashier_can_revoke_a_pending_pairing(
        self, terminal, api_client, branch, till, shift
    ):
        created = create_pairing(terminal, branch, till, shift).data
        revoked = terminal.post(f"{PAIRINGS_URL}{created['id']}/revoke/", {}, format="json")
        assert revoked.status_code == 200, revoked.data
        assert claim(api_client, created["pairing_token"]).status_code == 400


@pytest.mark.django_db
class TestBarcodeDelivery:
    def test_successful_delivery_round_trip(self, paired, till, product):
        sent = scan(paired["phone"])
        assert sent.status_code == 202, sent.data
        assert sent.data["status"] == "PENDING"
        event_id = sent.data["id"]

        pending = paired["terminal"].get(
            PENDING_URL, pending_params(paired["shift"], till)
        )
        assert pending.status_code == 200
        assert [row["id"] for row in pending.data] == [event_id]

        acked = paired["terminal"].post(
            f"{EVENTS_URL}{event_id}/ack/",
            {"outcome": "ADDED", "product": str(product.pk)},
            format="json",
        )
        assert acked.status_code == 200, acked.data

        status = paired["phone"].get(f"{EVENTS_URL}{event_id}/")
        assert status.data["status"] == "ACKED"
        assert status.data["outcome"] == "ADDED"
        assert status.data["product_name"] == product.name

        pending_after = paired["terminal"].get(
            PENDING_URL, pending_params(paired["shift"], till)
        )
        assert pending_after.data == []

    def test_unknown_barcode_ack_reaches_the_phone(self, paired, till):
        sent = scan(paired["phone"], barcode="999999")
        acked = paired["terminal"].post(
            f"{EVENTS_URL}{sent.data['id']}/ack/",
            {"outcome": "NOT_FOUND", "reason": "unknown_barcode"},
            format="json",
        )
        assert acked.status_code == 200
        status = paired["phone"].get(f"{EVENTS_URL}{sent.data['id']}/")
        assert status.data["outcome"] == "NOT_FOUND"

    def test_checkout_locked_rejection_reaches_the_phone(self, paired):
        sent = scan(paired["phone"])
        acked = paired["terminal"].post(
            f"{EVENTS_URL}{sent.data['id']}/ack/",
            {"outcome": "REJECTED", "reason": "checkout_locked"},
            format="json",
        )
        assert acked.status_code == 200
        status = paired["phone"].get(f"{EVENTS_URL}{sent.data['id']}/")
        assert status.data["outcome"] == "REJECTED"
        assert status.data["outcome_reason"] == "checkout_locked"

    def test_intentional_repeated_scans_each_deliver(self, paired, till, product):
        ids = []
        for _ in range(3):
            sent = scan(paired["phone"])
            assert sent.status_code == 202
            ids.append(sent.data["id"])
        pending = paired["terminal"].get(PENDING_URL, pending_params(paired["shift"], till))
        assert [row["id"] for row in pending.data] == ids
        for event_id in ids:
            acked = paired["terminal"].post(
                f"{EVENTS_URL}{event_id}/ack/",
                {"outcome": "ADDED", "product": str(product.pk)},
                format="json",
            )
            assert acked.status_code == 200

    def test_duplicate_client_event_id_is_idempotent(self, paired):
        event_id = uuid.uuid4()
        first = scan(paired["phone"], event_id=event_id)
        second = scan(paired["phone"], event_id=event_id)
        assert first.status_code == 202
        assert second.status_code == 200
        assert second.data["duplicate"] is True
        assert second.data["id"] == first.data["id"]
        assert ScannerEvent.objects.count() == 1

    def test_client_event_id_reuse_for_a_different_barcode_conflicts(self, paired):
        event_id = uuid.uuid4()
        assert scan(paired["phone"], barcode="111111", event_id=event_id).status_code == 202
        conflict = scan(paired["phone"], barcode="222222", event_id=event_id)
        assert conflict.status_code == 400

    def test_ack_is_applied_once(self, paired, product):
        sent = scan(paired["phone"])
        url = f"{EVENTS_URL}{sent.data['id']}/ack/"
        first = paired["terminal"].post(
            url, {"outcome": "ADDED", "product": str(product.pk)}, format="json"
        )
        second = paired["terminal"].post(
            url, {"outcome": "NOT_FOUND"}, format="json"
        )
        assert first.status_code == 200
        assert second.status_code == 200
        assert second.data["outcome"] == "ADDED"

    def test_stale_event_expires_and_cannot_be_acked_into_a_later_sale(self, paired, till):
        sent = scan(paired["phone"])
        event = ScannerEvent.objects.get(pk=sent.data["id"])
        ScannerEvent.objects.filter(pk=event.pk).update(
            expires_at=timezone.now() - timezone.timedelta(seconds=1)
        )
        pending = paired["terminal"].get(PENDING_URL, pending_params(paired["shift"], till))
        assert pending.data == []

        acked = paired["terminal"].post(
            f"{EVENTS_URL}{sent.data['id']}/ack/",
            {"outcome": "REJECTED", "reason": "checkout_locked"},
            format="json",
        )
        assert acked.status_code == 410
        status = paired["phone"].get(f"{EVENTS_URL}{sent.data['id']}/")
        assert status.data["status"] == "EXPIRED"
        assert status.data["outcome"] == ""

    def test_leading_zeros_are_preserved(self, paired):
        sent = scan(paired["phone"], barcode="0012345678905", barcode_format="EAN_13")
        assert sent.status_code == 202, sent.data
        assert sent.data["barcode"] == "0012345678905"
        assert ScannerEvent.objects.get(pk=sent.data["id"]).barcode == "0012345678905"

    @pytest.mark.parametrize(
        ("barcode", "fmt"),
        [
            ("123456789012", "EAN_13"),
            ("12345", "EAN_8"),
            ("12345678901A", "UPC_A"),
            ("ABC-!" * 20, "CODE_128"),
            ("", "CODE_128"),
            ("123\n456", ""),
            ("123456", "QR_CODE"),
            ("x" * 65, ""),
        ],
    )
    def test_invalid_barcodes_are_rejected(self, paired, barcode, fmt):
        response = scan(paired["phone"], barcode=barcode, barcode_format=fmt)
        assert response.status_code == 400
        assert not ScannerEvent.objects.exists()

    @pytest.mark.parametrize(
        ("barcode", "fmt"),
        [
            ("1234567890128", "EAN_13"),
            ("12345670", "EAN_8"),
            ("012345678905", "UPC_A"),
            ("0123456", "UPC_E"),
            ("00123456789012", "ITF"),
            ("ABC-123-x", "CODE_128"),
            ("CODE-39-X", "CODE_39"),
            ("00111111", ""),
        ],
    )
    def test_supported_formats_are_accepted(self, paired, barcode, fmt):
        response = scan(paired["phone"], barcode=barcode, barcode_format=fmt)
        assert response.status_code == 202, response.data
        assert response.data["barcode"] == barcode


@pytest.mark.django_db
class TestScannerTokenScope:
    def test_scanner_token_cannot_reach_ordinary_endpoints(self, paired):
        phone = paired["phone"]
        for url in (
            "/api/v2/products/",
            "/api/v2/auth/me/",
            "/api/v2/customers/",
        ):
            response = phone.get(url)
            assert response.status_code in (401, 403), (url, response.status_code)
        sale = phone.post(
            "/api/v2/sales/",
            {"payment_method": "CASH", "items": []},
            format="json",
        )
        assert sale.status_code in (401, 403)

    def test_unknown_scanner_token_is_refused(self):
        assert phone_client("zp_scan_nope").get(PHONE_SESSION_URL).status_code == 401

    def test_no_token_is_refused(self, api_client):
        assert api_client.post(
            EVENTS_URL,
            {
                "client_event_id": str(uuid.uuid4()),
                "barcode": "111111",
                "barcode_format": "CODE_128",
            },
            format="json",
        ).status_code in (401, 403)

    def test_heartbeat_and_status_report_the_binding(self, paired, till):
        status = paired["phone"].get(PHONE_SESSION_URL)
        assert status.status_code == 200
        assert status.data["till"] == str(till.pk)
        assert status.data["status"] == "ACTIVE"
        heartbeat = paired["phone"].post(
            "/api/v2/scanner/session/heartbeat/", {}, format="json"
        )
        assert heartbeat.status_code == 200
        paired["session"].refresh_from_db()
        assert paired["session"].last_seen_at is not None


@pytest.mark.django_db
class TestIsolation:
    def test_other_cashier_cannot_ack_or_see_the_event(
        self, paired, make_user, organization, branch, till
    ):
        other = make_user("cashier-other", role="CASHIER")
        UserBranchAccess.objects.create(user=other, branch=branch)
        other_till = Till.objects.create(
            organization=organization, branch=branch, name="Till 2"
        )
        other_shift = open_shift(other, other_till)

        sent = scan(paired["phone"])
        other_terminal = client_for(other)
        pending = other_terminal.get(PENDING_URL, pending_params(other_shift, other_till))
        assert pending.data == []
        acked = other_terminal.post(
            f"{EVENTS_URL}{sent.data['id']}/ack/",
            {"outcome": "NOT_FOUND"},
            format="json",
        )
        assert acked.status_code == 404
        assert ScannerEvent.objects.get(pk=sent.data["id"]).status == "PENDING"

    def test_cross_till_polling_sees_nothing(
        self, paired, cashier, branch, organization
    ):
        other_till = Till.objects.create(
            organization=organization, branch=branch, name="Till 9"
        )
        other_shift = open_shift(cashier, other_till)
        scan(paired["phone"])
        pending = paired["terminal"].get(
            PENDING_URL, pending_params(other_shift, other_till)
        )
        assert pending.data == []

    def test_cross_organization_product_cannot_be_acked(
        self, paired, product, other_organization
    ):
        from modules.catalog.models import Product

        rival_product = Product.objects.create(
            organization=other_organization,
            name="Rival Milk",
            sku="RIVAL-1",
            price="90.00",
            cost_price="70.00",
        )
        sent = scan(paired["phone"])
        acked = paired["terminal"].post(
            f"{EVENTS_URL}{sent.data['id']}/ack/",
            {"outcome": "ADDED", "product": str(rival_product.pk)},
            format="json",
        )
        assert acked.status_code == 404
        assert ScannerEvent.objects.get(pk=sent.data["id"]).status == "PENDING"
        assert product.pk is not None

    def test_foreign_organization_terminal_polling_is_empty(
        self, paired, db, foreign_branch, other_organization
    ):
        from conftest import system_role
        from modules.accounts.models import User

        rival = User.objects.create_user(
            username="rival-scanner",
            password="test-password-1",
            organization=other_organization,
        )
        UserRole.objects.create(user=rival, role=system_role("CASHIER"))
        UserBranchAccess.objects.create(user=rival, branch=foreign_branch)
        rival_till = Till.objects.create(
            organization=other_organization, branch=foreign_branch, name="Rival Till"
        )
        rival_shift = open_shift(rival, rival_till)
        scan(paired["phone"])
        pending = client_for(rival).get(
            PENDING_URL, pending_params(rival_shift, rival_till)
        )
        assert pending.data == []


@pytest.mark.django_db
class TestRevocation:
    def test_cashier_disconnect_revokes_the_phone(self, paired):
        response = paired["terminal"].delete(f"{SESSIONS_URL}{paired['session'].pk}/")
        assert response.status_code == 200, response.data
        assert response.data["status"] == "REVOKED"
        assert paired["phone"].get(PHONE_SESSION_URL).status_code == 401
        assert scan(paired["phone"]).status_code == 401

    def test_phone_disconnect_revokes_itself(self, paired):
        response = paired["phone"].post(
            "/api/v2/scanner/session/disconnect/", {}, format="json"
        )
        assert response.status_code == 200
        assert paired["phone"].get(PHONE_SESSION_URL).status_code == 401
        sessions = paired["terminal"].get(SESSIONS_URL)
        assert sessions.data[0]["status"] == "REVOKED"

    def test_closing_the_shift_revokes_the_phone(self, paired, cashier):
        close = paired["terminal"].post(
            f"/api/v2/cash-sessions/{paired['shift'].pk}/close/",
            {"counted_cash": "1000.00"},
            format="json",
        )
        assert close.status_code == 200, close.data
        paired["session"].refresh_from_db()
        assert paired["session"].status == "REVOKED"
        assert paired["session"].revoke_reason == "shift_closed"
        assert paired["phone"].get(PHONE_SESSION_URL).status_code == 401
        assert scan(paired["phone"]).status_code == 401

    def test_logout_revokes_the_phone(self, paired):
        response = paired["terminal"].post("/api/v2/auth/logout/", {}, format="json")
        assert response.status_code == 200, response.data
        paired["session"].refresh_from_db()
        assert paired["session"].status == "REVOKED"
        assert paired["session"].revoke_reason == "logout"
        assert paired["phone"].get(PHONE_SESSION_URL).status_code == 401

    def test_pending_events_die_with_the_session(self, paired, till):
        sent = scan(paired["phone"])
        paired["terminal"].delete(f"{SESSIONS_URL}{paired['session'].pk}/")
        pending = paired["terminal"].get(PENDING_URL, pending_params(paired["shift"], till))
        assert pending.data == []
        acked = paired["terminal"].post(
            f"{EVENTS_URL}{sent.data['id']}/ack/",
            {"outcome": "NOT_FOUND"},
            format="json",
        )
        assert acked.status_code == 409


@pytest.mark.django_db
class TestExistingTillBehaviourIsUnchanged:
    """USB scanning and checkout share nothing with the phone transport
    except the terminal's own lookup/cart code, which these pin down."""

    def test_usb_barcode_lookup_still_works_while_paired(
        self, paired, product, product_barcode, branch
    ):
        response = paired["terminal"].get(
            "/api/v2/products/search/",
            {"barcode": product_barcode.barcode, "branch": str(branch.pk)},
        )
        assert response.status_code == 200
        assert response.data["id"] == str(product.pk)

    def test_cash_checkout_still_works_while_paired(self, paired, product, till, shift):
        response = paired["terminal"].post(
            "/api/v2/sales/",
            {
                "payment_method": "CASH",
                "till": str(till.pk),
                "items": [{"product": str(product.pk), "quantity": 2}],
            },
            format="json",
        )
        assert response.status_code == 201, response.data
        assert str(response.data["cash_session"]) == str(shift.pk)
