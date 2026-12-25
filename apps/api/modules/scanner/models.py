"""Mobile barcode scanner pairing, sessions and scan events.

The phone never receives a cashier credential. A cashier terminal mints a
short-lived, single-use pairing token; the phone exchanges it once for a
dedicated scanner-session token that can do exactly one thing: submit
barcode events to its bound terminal. Only SHA-256 hashes of both tokens are
stored, so a database leak does not hand out a usable token and a log line
can never contain one (the raw values exist only in the create/claim
responses, once).

Every row is bound to organization + branch + till + cashier + the open
cash session (the shift) that existed when the terminal paired. Delivery
re-checks that binding — cross-tenant and cross-till delivery is impossible
because the terminal only ever sees events for its own binding, and the phone
only ever writes events into its own binding.
"""

from django.conf import settings
from django.db import models

from modules.core.models import BaseModel


class ScannerPairing(BaseModel):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CLAIMED = "CLAIMED", "Claimed"
        EXPIRED = "EXPIRED", "Expired"
        REVOKED = "REVOKED", "Revoked"

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="scanner_pairings",
        on_delete=models.PROTECT,
    )
    branch = models.ForeignKey(
        "branches.Branch",
        related_name="scanner_pairings",
        on_delete=models.PROTECT,
    )
    till = models.ForeignKey(
        "branches.Till",
        related_name="scanner_pairings",
        on_delete=models.PROTECT,
    )
    cash_session = models.ForeignKey(
        "branches.CashSession",
        related_name="scanner_pairings",
        on_delete=models.PROTECT,
        help_text="The open shift this pairing is bound to; closing it revokes the pairing.",
    )
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="scanner_pairings",
        on_delete=models.PROTECT,
    )
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    expires_at = models.DateTimeField()
    claimed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    device_label = models.CharField(max_length=80, blank=True, default="")

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["organization", "status"], name="idx_scanner_pairing_org_status"),
            models.Index(
                fields=["till", "cash_session", "status"], name="idx_scanner_pairing_binding"
            ),
        ]

    def __str__(self):
        return f"Scanner pairing {self.pk} ({self.status})"


class ScannerSession(BaseModel):
    """A claimed phone session. ``request.auth`` carries this object (see
    ``modules.scanner.authentication``); the project-wide ``HasPermission``
    refuses it for every ordinary view, so a scanner token can never reach
    catalogue, customer, payment or admin endpoints."""

    # Duck-typed marker checked by modules.accounts.permissions.HasPermission.
    is_scanner_session = True

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        REVOKED = "REVOKED", "Revoked"

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="scanner_sessions",
        on_delete=models.PROTECT,
    )
    branch = models.ForeignKey(
        "branches.Branch",
        related_name="scanner_sessions",
        on_delete=models.PROTECT,
    )
    till = models.ForeignKey(
        "branches.Till",
        related_name="scanner_sessions",
        on_delete=models.PROTECT,
    )
    cash_session = models.ForeignKey(
        "branches.CashSession",
        related_name="scanner_sessions",
        on_delete=models.PROTECT,
        help_text="The shift this phone is bound to; closing it revokes the phone.",
    )
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="scanner_sessions",
        on_delete=models.PROTECT,
    )
    pairing = models.OneToOneField(
        ScannerPairing,
        related_name="session",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.ACTIVE, db_index=True
    )
    device_label = models.CharField(max_length=80, blank=True, default="")
    user_agent = models.CharField(max_length=255, blank=True, default="")
    last_seen_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["organization", "status"], name="idx_scanner_session_org_status"),
            models.Index(
                fields=["till", "cash_session", "status"], name="idx_scanner_session_binding"
            ),
            models.Index(fields=["cashier", "status"], name="idx_scanner_session_cashier"),
        ]

    def __str__(self):
        return f"Scanner session {self.pk} at {self.till} ({self.status})"


class ScannerEvent(BaseModel):
    """One barcode read by a phone, awaiting (or carrying) the terminal's ack.

    ``client_event_id`` is generated on the phone; the unique constraint on
    (scanner_session, client_event_id) makes a retried submission idempotent
    instead of a second cart addition. ``expires_at`` is short (30 seconds):
    a scan the terminal never picked up in time expires rather than landing
    in a later transaction.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACKED = "ACKED", "Acknowledged"
        EXPIRED = "EXPIRED", "Expired"

    class Outcome(models.TextChoices):
        ADDED = "ADDED", "Added to cart"
        NOT_FOUND = "NOT_FOUND", "Product not found"
        REJECTED = "REJECTED", "Rejected by terminal"

    organization = models.ForeignKey(
        "organizations.Organization",
        related_name="scanner_events",
        on_delete=models.PROTECT,
    )
    branch = models.ForeignKey(
        "branches.Branch",
        related_name="scanner_events",
        on_delete=models.PROTECT,
    )
    till = models.ForeignKey(
        "branches.Till",
        related_name="scanner_events",
        on_delete=models.PROTECT,
    )
    cash_session = models.ForeignKey(
        "branches.CashSession",
        related_name="scanner_events",
        on_delete=models.PROTECT,
    )
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="scanner_events",
        on_delete=models.PROTECT,
    )
    scanner_session = models.ForeignKey(
        ScannerSession,
        related_name="events",
        on_delete=models.PROTECT,
    )
    client_event_id = models.UUIDField()
    # Barcode text exactly as decoded/typed: leading zeros are preserved
    # because this is (and stays) a string, never a number.
    barcode = models.CharField(max_length=64)
    barcode_format = models.CharField(max_length=32, blank=True, default="")
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    outcome = models.CharField(max_length=12, choices=Outcome.choices, blank=True, default="")
    outcome_reason = models.CharField(max_length=64, blank=True, default="")
    product = models.ForeignKey(
        "catalog.Product",
        related_name="scanner_events",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    product_name = models.CharField(max_length=255, blank=True, default="")
    acked_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["scanner_session", "client_event_id"],
                name="uniq_scanner_client_event",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "status"], name="idx_scanner_event_org_status"),
            models.Index(
                fields=["till", "cash_session", "status", "created_at"],
                name="idx_scanner_event_terminal",
            ),
        ]

    def __str__(self):
        return f"Scanner event {self.pk} {self.barcode} ({self.status})"
