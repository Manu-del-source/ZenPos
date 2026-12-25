"""Pairing, session and scan-event rules for the mobile barcode scanner.

Transport note: the deployed API is a single-process Gunicorn WSGI service
(one worker, four threads — see the Docker Compose notes in the README) with
no Channels/WebSocket layer and a process-local throttle cache. Adding
WebSockets would mean replacing that deployment shape. The scanner therefore
uses short authenticated HTTPS polling, which works unchanged on Docker,
Windows/Linux standalone, cloud VPS and Tailscale installs:

* the phone POSTs a scan event (idempotent on its client-generated UUID);
* the terminal polls for pending events on its own binding every couple of
  seconds and resolves each through the existing ``/products/search/``
  barcode lookup and cart logic;
* the terminal acknowledges each event once (ADDED / NOT_FOUND / REJECTED);
* the phone polls that one event until the ack lands or it expires.

Events live for 30 seconds. Nothing is queued on the phone for replay after
a disconnect: an unsent or expired scan must be scanned again, deliberately,
into the transaction currently open on the terminal.
"""

import hashlib
import re
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from modules.accounts.permissions import (
    tenant_is_active,
    user_has_permission_at_branch,
)
from modules.accounts.stations import allows_till, restaurant, station
from modules.branches.models import CashSession
from modules.core.audit import record_audit

PAIRING_TTL = timedelta(minutes=5)
SCANNER_SESSION_TTL = timedelta(hours=12)
EVENT_TTL = timedelta(seconds=30)

PAIRING_PREFIX = "zp_pair_"
SCANNER_PREFIX = "zp_scan_"

# Barcode formats the phone camera decodes (ZXing names, with the dashed
# spellings a manual entry might use). Each maps to the shape its check
# digit / symbology guarantees.
_FORMAT_PATTERNS = {
    "EAN_13": re.compile(r"^\d{13}$"),
    "EAN13": re.compile(r"^\d{13}$"),
    "EAN_8": re.compile(r"^\d{8}$"),
    "EAN8": re.compile(r"^\d{8}$"),
    "UPC_A": re.compile(r"^\d{12}$"),
    "UPCA": re.compile(r"^\d{12}$"),
    "UPC_E": re.compile(r"^\d{6,8}$"),
    "UPCE": re.compile(r"^\d{6,8}$"),
    "ITF": re.compile(r"^\d{4,14}$"),
    "CODE_128": re.compile(r"^[\x21-\x7e]{1,64}$"),
    "CODE128": re.compile(r"^[\x21-\x7e]{1,64}$"),
    "CODE_39": re.compile(r"^[A-Za-z0-9\-.$/+% ]{1,64}$"),
    "CODE39": re.compile(r"^[A-Za-z0-9\-.$/+% ]{1,64}$"),
}

PRINTABLE = re.compile(r"^[\x20-\x7e]+$")


def hash_token(raw_token: str) -> str:
    """The only token material ever stored. Hashing means a database or log
    leak does not disclose a usable pairing or scanner credential."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def normalize_format(barcode_format) -> str:
    value = str(barcode_format or "").strip().upper().replace("-", "_")
    return value


def validate_barcode(barcode, barcode_format="") -> tuple[str, str]:
    """Validate one scanned/typed barcode, preserving leading zeros.

    Returns ``(barcode, normalized_format)``. Raises ``ValidationError`` with
    a ``barcode`` key. A format of blank (manual entry of an internal code)
    accepts any printable, control-free value up to the catalogue column
    width; a named format must match its symbology shape.
    """
    cleaned = str(barcode if barcode is not None else "").strip()
    fmt = normalize_format(barcode_format)
    if not cleaned:
        raise ValidationError({"barcode": "A barcode is required."})
    if len(cleaned) > 64:
        raise ValidationError({"barcode": "Barcode is too long."})
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned) or not PRINTABLE.match(
        cleaned
    ):
        raise ValidationError({"barcode": "Barcode contains unsupported characters."})
    if fmt:
        pattern = _FORMAT_PATTERNS.get(fmt)
        if pattern is None:
            raise ValidationError({"barcode_format": "Unsupported barcode format."})
        if not pattern.match(cleaned):
            raise ValidationError(
                {"barcode": f"Barcode does not match the {fmt.replace('_', '-')}d format."}
            )
    return cleaned, fmt


def _clean_device_label(value) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or "")).strip()
    return text[:80]


def _binding_for(cashier, branch, till, cash_session):
    """Validate the terminal binding a pairing/session will be tied to.

    Shared by pairing creation: the till must belong to the branch and
    organization, the shift must be open at that till and owned by this
    cashier, and a station-restricted cashier must be at their own till.
    """
    organization = getattr(cashier, "organization", None)
    if organization is None and not getattr(cashier, "is_superuser", False):
        raise PermissionDenied("A cashier account with an organization is required.")
    if organization is None:
        organization = till.organization
    if (
        branch.organization_id != organization.pk
        or till.organization_id != organization.pk
        or till.branch_id != branch.pk
        or not branch.is_active
        or not till.is_active
    ):
        raise PermissionDenied("This till is not available at that branch.")
    if (
        cash_session.till_id != till.pk
        or cash_session.branch_id != branch.pk
        or cash_session.organization_id != organization.pk
        or cash_session.status != CashSession.Status.OPEN
        or cash_session.opened_by_id != cashier.pk
    ):
        raise PermissionDenied("Open a shift at this till before pairing a phone scanner.")
    if not getattr(cashier, "is_superuser", False):
        allowed = set(cashier.branch_access.values_list("branch_id", flat=True))
        if allowed and branch.pk not in allowed:
            raise PermissionDenied("You are not posted to this branch.")
    assigned = station(cashier)
    if assigned is not None:
        if restaurant(assigned):
            raise PermissionDenied("Phone scanning is for the retail barcode register.")
        if not allows_till(assigned, till):
            raise PermissionDenied("This till is not your assigned cashier station.")
    if not (
        user_has_permission_at_branch(cashier, "products.scan", branch.pk)
        or user_has_permission_at_branch(cashier, "products.view", branch.pk)
    ):
        raise PermissionDenied("Barcode lookup is not permitted at this branch.")
    return organization


def create_pairing(*, cashier, branch, till, cash_session, request=None):
    """Mint a single-use pairing token for one terminal binding.

    Creating a new pairing revokes any still-pending pairings for the same
    binding, so the QR code on screen is always the only live one.
    Returns ``(pairing, raw_token)``; the raw token is returned once here and
    never stored or logged.
    """
    from .models import ScannerPairing

    now = timezone.now()
    with transaction.atomic():
        organization = _binding_for(cashier, branch, till, cash_session)
        ScannerPairing.objects.filter(
            till_id=till.pk,
            cash_session_id=cash_session.pk,
            cashier_id=cashier.pk,
            status=ScannerPairing.Status.PENDING,
        ).update(status=ScannerPairing.Status.REVOKED, revoked_at=now)
        raw_token = _new_token(PAIRING_PREFIX)
        pairing = ScannerPairing.objects.create(
            organization=organization,
            branch=branch,
            till=till,
            cash_session=cash_session,
            cashier=cashier,
            token_hash=hash_token(raw_token),
            expires_at=now + PAIRING_TTL,
        )
        record_audit(
            action="scanner.pairing_created",
            entity_type="scanner_pairing",
            entity_id=pairing.pk,
            actor=cashier,
            request=request,
            branch=branch,
            after={"till": str(till.pk), "cash_session": str(cash_session.pk)},
        )
    return pairing, raw_token


def claim_pairing(*, raw_token, device_label="", user_agent="", request=None):
    """Exchange a pairing token for a scanner session, exactly once.

    The token row is locked, so two phones racing the same QR code cannot
    both claim it: the loser sees a spent token. Any previously active
    session for the same binding is revoked \u2014 one phone per terminal shift.
    Returns ``(session, raw_scanner_token)``.
    """
    from .models import ScannerPairing, ScannerSession

    cleaned = str(raw_token or "").strip()
    if not cleaned:
        raise ValidationError({"detail": "Pairing code is invalid or expired."})
    now = timezone.now()
    # Refusals are raised *after* the atomic block commits: an expired or
    # no-longer-valid pairing must keep the EXPIRED/REVOKED status recorded
    # here, and raising inside the block would roll that bookkeeping back.
    session = None
    raw_scanner_token = None
    refused = False
    with transaction.atomic():
        pairing = (
            ScannerPairing.objects.select_for_update()
            .select_related("organization", "branch", "till", "cash_session", "cashier")
            .filter(token_hash=hash_token(cleaned))
            .first()
        )
        # One generic answer for unknown / spent / expired / revoked: the
        # endpoint must not become an oracle for token state.
        if pairing is None:
            refused = True
        else:
            if pairing.status == ScannerPairing.Status.PENDING and pairing.expires_at <= now:
                pairing.status = ScannerPairing.Status.EXPIRED
                pairing.save(update_fields=["status", "updated_at"])
            if pairing.status != ScannerPairing.Status.PENDING:
                refused = True

        if not refused:
            cashier = pairing.cashier
            if (
                not cashier.is_active
                or not tenant_is_active(cashier)
                or pairing.cash_session.status != CashSession.Status.OPEN
                or not pairing.till.is_active
                or not pairing.branch.is_active
            ):
                pairing.status = ScannerPairing.Status.REVOKED
                pairing.revoked_at = now
                pairing.save(update_fields=["status", "revoked_at", "updated_at"])
                refused = True

        if not refused:
            label = _clean_device_label(device_label)
            ScannerSession.objects.filter(
                till_id=pairing.till_id,
                cash_session_id=pairing.cash_session_id,
                cashier_id=cashier.pk,
                status=ScannerSession.Status.ACTIVE,
            ).update(
                status=ScannerSession.Status.REVOKED,
                revoked_at=now,
                revoke_reason="replaced_by_new_pairing",
            )
            raw_scanner_token = _new_token(SCANNER_PREFIX)
            session = ScannerSession.objects.create(
                organization=pairing.organization,
                branch=pairing.branch,
                till=pairing.till,
                cash_session=pairing.cash_session,
                cashier=cashier,
                pairing=pairing,
                token_hash=hash_token(raw_scanner_token),
                device_label=label,
                user_agent=str(user_agent or "")[:255],
                last_seen_at=now,
                expires_at=now + SCANNER_SESSION_TTL,
            )
            pairing.status = ScannerPairing.Status.CLAIMED
            pairing.claimed_at = now
            pairing.device_label = label
            pairing.save(update_fields=["status", "claimed_at", "device_label", "updated_at"])
            record_audit(
                action="scanner.paired",
                entity_type="scanner_session",
                entity_id=session.pk,
                actor=cashier,
                request=request,
                branch=pairing.branch,
                after={
                    "till": str(pairing.till_id),
                    "cash_session": str(pairing.cash_session_id),
                    "device_label": label,
                },
            )
    if refused:
        raise ValidationError({"detail": "Pairing code is invalid or expired."})
    return session, raw_scanner_token

def revoke_pairing(pairing, *, actor=None, request=None, reason="cashier_revoked"):
    now = timezone.now()
    if pairing.status != "PENDING":
        return pairing
    pairing.status = "REVOKED"
    pairing.revoked_at = now
    pairing.save(update_fields=["status", "revoked_at", "updated_at"])
    record_audit(
        action="scanner.pairing_revoked",
        entity_type="scanner_pairing",
        entity_id=pairing.pk,
        actor=actor,
        request=request,
        branch=pairing.branch,
        after={"reason": reason},
    )
    return pairing


def revoke_session(session, *, reason, actor=None, request=None) -> bool:
    """Revoke one active session. Returns True when this call revoked it."""
    from .models import ScannerSession

    if session.status != ScannerSession.Status.ACTIVE:
        return False
    now = timezone.now()
    session.status = ScannerSession.Status.REVOKED
    session.revoked_at = now
    session.revoke_reason = str(reason)[:64]
    session.save(update_fields=["status", "revoked_at", "revoke_reason", "updated_at"])
    record_audit(
        action="scanner.session_revoked",
        entity_type="scanner_session",
        entity_id=session.pk,
        actor=actor,
        request=request,
        branch=session.branch,
        after={"reason": session.revoke_reason},
    )
    return True


def revoke_sessions_for_cashier(cashier, *, reason, request=None) -> int:
    """Logout hook: a phone must not outlive the cashier's signed-in session."""
    from .models import ScannerPairing, ScannerSession

    now = timezone.now()
    count = 0
    for session in ScannerSession.objects.filter(
        cashier_id=cashier.pk, status=ScannerSession.Status.ACTIVE
    ):
        if revoke_session(session, reason=reason, actor=cashier, request=request):
            count += 1
    ScannerPairing.objects.filter(
        cashier_id=cashier.pk, status=ScannerPairing.Status.PENDING
    ).update(status=ScannerPairing.Status.REVOKED, revoked_at=now)
    return count


def revoke_for_cash_session(cash_session, *, reason="shift_closed", request=None) -> int:
    """Shift-close hook: phones bound to the closed shift stop at once."""
    from .models import ScannerPairing, ScannerSession

    now = timezone.now()
    count = 0
    for session in ScannerSession.objects.filter(
        cash_session_id=cash_session.pk, status=ScannerSession.Status.ACTIVE
    ):
        if revoke_session(
            session, reason=reason, actor=session.cashier, request=request
        ):
            count += 1
    ScannerPairing.objects.filter(
        cash_session_id=cash_session.pk, status=ScannerPairing.Status.PENDING
    ).update(status=ScannerPairing.Status.REVOKED, revoked_at=now)
    return count


def scanner_session_is_usable(session) -> bool:
    """Every scanner request re-checks the binding, so closing the shift,
    deactivating the cashier/till or suspending the tenant stops a phone
    even before any explicit revocation row is written."""
    from .models import ScannerSession

    if session is None or session.status != ScannerSession.Status.ACTIVE:
        return False
    now = timezone.now()
    if session.expires_at <= now:
        return False
    cashier = session.cashier
    return bool(
        cashier.is_active
        and tenant_is_active(cashier)
        and session.till.is_active
        and session.branch.is_active
        and session.cash_session.status == CashSession.Status.OPEN
    )


def expire_event(event) -> bool:
    """Move a pending event past its TTL to EXPIRED. Returns True if moved."""
    from .models import ScannerEvent

    if event.status != ScannerEvent.Status.PENDING:
        return False
    if event.expires_at > timezone.now():
        return False
    event.status = ScannerEvent.Status.EXPIRED
    event.save(update_fields=["status", "updated_at"])
    return True


def expire_stale_pending(*, till_id, cash_session_id, cashier_id) -> int:
    from .models import ScannerEvent

    return ScannerEvent.objects.filter(
        till_id=till_id,
        cash_session_id=cash_session_id,
        cashier_id=cashier_id,
        status=ScannerEvent.Status.PENDING,
        expires_at__lte=timezone.now(),
    ).update(status=ScannerEvent.Status.EXPIRED)
