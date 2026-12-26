"""Scanner-token authentication.

The phone authenticates with its dedicated scanner-session token in the
``X-ZenPOS-Scanner-Token`` header — never with the cashier's JWT, and never
with a credential embedded in the pairing QR code (the QR carries only the
single-use pairing token, exchanged once over HTTPS).

``request.user`` is the bound cashier and ``request.auth`` is the
``ScannerSession``. Ordinary views refuse scanner auth centrally (see
``modules.accounts.permissions.HasPermission``), so this authentication can
only ever be used by the scanner views that explicitly opt in via
``IsScannerSession``.
"""

from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication
from rest_framework.permissions import BasePermission

from .services import hash_token, scanner_session_is_usable

HEADER = "HTTP_X_ZENPOS_SCANNER_TOKEN"


class ScannerTokenAuthentication(BaseAuthentication):
    def authenticate(self, request):
        raw_token = (request.META.get(HEADER) or "").strip()
        if not raw_token:
            return None

        from .models import ScannerSession

        session = (
            ScannerSession.objects.select_related(
                "cashier", "till", "branch", "cash_session", "organization", "employee"
            )
            .filter(token_hash=hash_token(raw_token))
            .first()
        )
        # Unknown token and dead token get the same refusal: no oracle.
        if session is None or not scanner_session_is_usable(session):
            raise exceptions.AuthenticationFailed(
                "Scanner session is no longer active. Ask the terminal operator to pair again."
            )

        # Touch last-seen at most once a minute so polling does not turn
        # every heartbeat into a write.
        now = timezone.now()
        if session.last_seen_at is None or (now - session.last_seen_at).total_seconds() > 60:
            ScannerSession.objects.filter(pk=session.pk).update(last_seen_at=now)
            session.last_seen_at = now
        return session.cashier, session

    def authenticate_header(self, request):
        return "X-ZenPOS-Scanner-Token"


class IsScannerSession(BasePermission):
    message = "A paired phone scanner session is required."

    def has_permission(self, request, view):
        auth = getattr(request, "auth", None)
        if not getattr(auth, "is_scanner_session", False):
            return False
        return scanner_session_is_usable(auth)
