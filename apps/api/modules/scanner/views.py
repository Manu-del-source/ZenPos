"""Scanner API views.

Two trust zones, kept apart deliberately:

* Cashier-terminal views use the normal JWT + ``HasPermission`` layer and
  are scoped to sessions/pairings the caller owns at the named till/shift.
* Phone views use ``ScannerTokenAuthentication`` + ``IsScannerSession`` and
  can only read/write rows inside their own binding.

URLs are mounted under ``/api/v2/scanner/…`` (see urls.py).
"""

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from modules.branches.models import Branch, CashSession, Till
from modules.catalog.models import Product
from modules.core.audit import record_audit

from .authentication import IsScannerSession, ScannerTokenAuthentication
from .models import ScannerEvent, ScannerPairing, ScannerSession
from .serializers import (
    EventAckSerializer,
    PairingClaimSerializer,
    PairingCreateSerializer,
    ScanCreateSerializer,
    event_payload,
    session_payload,
)
from .services import (
    EVENT_TTL,
    claim_pairing,
    create_pairing,
    expire_event,
    expire_stale_pending,
    revoke_pairing,
    revoke_session,
    validate_barcode,
)


class PairingCreateView(APIView):
    """Mint a pairing token for the caller's open shift at one till."""

    required_permissions = ("sales.create",)
    throttle_scope = "scanner_pairing"
    throttle_classes = [ScopedRateThrottle]

    def post(self, request):
        serializer = PairingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = request.user
        organization = getattr(user, "organization", None)
        branch_qs = Branch.objects.all()
        till_qs = Till.objects.all()
        session_qs = CashSession.objects.all()
        if not getattr(user, "is_superuser", False):
            if organization is None:
                raise PermissionDenied("A cashier account with an organization is required.")
            branch_qs = branch_qs.filter(organization=organization)
            till_qs = till_qs.filter(organization=organization)
            session_qs = session_qs.filter(organization=organization)
        branch = get_object_or_404(branch_qs, pk=data["branch"])
        till = get_object_or_404(till_qs, pk=data["till"])
        cash_session = get_object_or_404(session_qs, pk=data["cash_session"])
        pairing, raw_token = create_pairing(
            cashier=user,
            branch=branch,
            till=till,
            cash_session=cash_session,
            request=request,
        )
        return Response(
            {
                "id": str(pairing.pk),
                "pairing_token": raw_token,
                # Relative on purpose: the cashier builds the absolute URL
                # from the origin they are actually using (LAN, Tailscale or
                # public HTTPS), so FRONTEND_URL need not be phone-reachable.
                "pairing_path": f"/scanner?pair={raw_token}",
                "expires_at": pairing.expires_at.isoformat(),
                "branch": str(branch.pk),
                "till": str(till.pk),
                "till_name": till.name,
                "cash_session": str(cash_session.pk),
            },
            status=status.HTTP_201_CREATED,
        )


class PairingClaimView(APIView):
    """Phone side: exchange a pairing token for a scanner session (once)."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "scanner_claim"
    throttle_classes = [ScopedRateThrottle]

    def post(self, request):
        serializer = PairingClaimSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session, raw_token = claim_pairing(
            raw_token=serializer.validated_data["pairing_token"],
            device_label=serializer.validated_data.get("device_label", ""),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            request=request,
        )
        payload = session_payload(session)
        payload["scanner_token"] = raw_token
        return Response(payload, status=status.HTTP_201_CREATED)


class PairingRevokeView(APIView):
    required_permissions = ("sales.create",)

    def post(self, request, pk):
        user = request.user
        queryset = ScannerPairing.objects.filter(cashier=user)
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        pairing = get_object_or_404(queryset, pk=pk)
        revoke_pairing(pairing, actor=user, request=request)
        return Response({"id": str(pairing.pk), "status": pairing.status})


class ScannerSessionListView(APIView):
    """The terminal's view of its bound phone session(s)."""

    required_permissions = ("sales.create",)

    def get(self, request):
        user = request.user
        queryset = (
            ScannerSession.objects.select_related("branch", "till", "cashier")
            .filter(cashier=user)
            .order_by("-created_at", "-id")
        )
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        till_id = request.query_params.get("till")
        cash_session_id = request.query_params.get("cash_session")
        if till_id:
            queryset = queryset.filter(till_id=till_id)
        if cash_session_id:
            queryset = queryset.filter(cash_session_id=cash_session_id)
        return Response([session_payload(session) for session in queryset[:10]])


class ScannerSessionRevokeView(APIView):
    required_permissions = ("sales.create",)

    def delete(self, request, pk):
        return self._revoke(request, pk)

    def post(self, request, pk):
        return self._revoke(request, pk)

    def _revoke(self, request, pk):
        user = request.user
        queryset = ScannerSession.objects.filter(cashier=user)
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        session = get_object_or_404(queryset.select_related("branch"), pk=pk)
        revoke_session(session, reason="cashier_disconnect", actor=user, request=request)
        return Response(session_payload(session))


class _ScannerPhoneView(APIView):
    authentication_classes = [ScannerTokenAuthentication]
    permission_classes = [IsScannerSession]
    throttle_scope = "scanner_poll"
    throttle_classes = [ScopedRateThrottle]


class ScannerSessionStatusView(_ScannerPhoneView):
    def get(self, request):
        return Response(session_payload(request.auth))


class ScannerHeartbeatView(_ScannerPhoneView):
    def post(self, request):
        now = timezone.now()
        ScannerSession.objects.filter(pk=request.auth.pk).update(last_seen_at=now)
        request.auth.last_seen_at = now
        return Response(session_payload(request.auth))


class ScannerDisconnectView(_ScannerPhoneView):
    throttle_scope = "scanner_scan"

    def post(self, request):
        session = request.auth
        revoke_session(session, reason="phone_disconnect", actor=session.cashier, request=request)
        return Response({"id": str(session.pk), "status": session.status})


class ScanCreateView(_ScannerPhoneView):
    """Phone submits one decoded barcode. Idempotent on client_event_id."""

    throttle_scope = "scanner_scan"

    def post(self, request):
        serializer = ScanCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        barcode, fmt = validate_barcode(
            data["barcode"], data.get("barcode_format", "")
        )
        session = request.auth
        existing = ScannerEvent.objects.filter(
            scanner_session=session, client_event_id=data["client_event_id"]
        ).first()
        if existing is not None:
            if existing.barcode != barcode:
                raise ValidationError(
                    {"detail": "This scan event id was already used for a different barcode."}
                )
            expire_event(existing)
            return Response(
                event_payload(existing, duplicate=True),
                status=status.HTTP_200_OK,
            )
        now = timezone.now()
        event = ScannerEvent.objects.create(
            organization=session.organization,
            branch=session.branch,
            till=session.till,
            cash_session=session.cash_session,
            cashier=session.cashier,
            scanner_session=session,
            client_event_id=data["client_event_id"],
            barcode=barcode,
            barcode_format=fmt,
            expires_at=now + EVENT_TTL,
        )
        return Response(event_payload(event), status=status.HTTP_202_ACCEPTED)


class ScannerEventStatusView(_ScannerPhoneView):
    throttle_scope = "scanner_poll"

    def get(self, request, pk):
        event = get_object_or_404(
            ScannerEvent.objects.filter(scanner_session=request.auth), pk=pk
        )
        expire_event(event)
        return Response(event_payload(event))


class PendingEventsView(APIView):
    """Terminal polls here for scans waiting on its binding."""

    required_permissions = ("sales.create",)

    def get(self, request):
        user = request.user
        till_id = request.query_params.get("till")
        cash_session_id = request.query_params.get("cash_session")
        if not till_id or not cash_session_id:
            raise ValidationError({"detail": "till and cash_session are required."})
        active = ScannerSession.objects.filter(
            cashier=user,
            till_id=till_id,
            cash_session_id=cash_session_id,
            status=ScannerSession.Status.ACTIVE,
        )
        if not getattr(user, "is_superuser", False):
            active = active.filter(organization=getattr(user, "organization", None))
        if not active.exists():
            return Response([])
        expire_stale_pending(
            till_id=till_id, cash_session_id=cash_session_id, cashier_id=user.pk
        )
        events = (
            ScannerEvent.objects.filter(
                till_id=till_id,
                cash_session_id=cash_session_id,
                cashier=user,
                status=ScannerEvent.Status.PENDING,
                scanner_session__status=ScannerSession.Status.ACTIVE,
            )
            .select_related("scanner_session")
            .order_by("created_at", "id")[:20]
        )
        return Response([event_payload(event) for event in events])


class EventAckView(APIView):
    """Terminal acknowledges one event, exactly once."""

    required_permissions = ("sales.create",)

    def post(self, request, pk):
        serializer = EventAckSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = request.user
        queryset = ScannerEvent.objects.select_related("scanner_session", "product")
        if not getattr(user, "is_superuser", False):
            queryset = queryset.filter(organization=getattr(user, "organization", None))
        event = get_object_or_404(queryset.filter(cashier=user), pk=pk)

        now = timezone.now()
        if event.status == ScannerEvent.Status.ACKED:
            # A retried ack (lost response) returns the recorded outcome
            # instead of applying a second, possibly different, one.
            return Response(event_payload(event))
        if event.status == ScannerEvent.Status.EXPIRED or event.expires_at <= now:
            if event.status == ScannerEvent.Status.PENDING:
                event.status = ScannerEvent.Status.EXPIRED
                event.save(update_fields=["status", "updated_at"])
            return Response(
                {"detail": "This scan has expired and was not added to the sale."},
                status=status.HTTP_410_GONE,
            )
        if event.scanner_session.status != ScannerSession.Status.ACTIVE:
            return Response(
                {"detail": "The phone scanner session is no longer active."},
                status=status.HTTP_409_CONFLICT,
            )
        if event.cash_session.status != CashSession.Status.OPEN:
            return Response(
                {"detail": "The shift for this scan has closed."},
                status=status.HTTP_409_CONFLICT,
            )

        outcome = data["outcome"]
        product = None
        if outcome == ScannerEvent.Outcome.ADDED:
            product_id = data.get("product")
            if not product_id:
                raise ValidationError({"product": "A product is required for an ADDED outcome."})
            product = get_object_or_404(
                Product.objects.filter(
                    organization=event.organization, is_active=True, deleted_at__isnull=True
                ),
                pk=product_id,
            )
        event.status = ScannerEvent.Status.ACKED
        event.outcome = outcome
        event.outcome_reason = data.get("reason", "")
        event.product = product
        event.product_name = product.name if product else ""
        event.acked_at = now
        event.save(
            update_fields=[
                "status",
                "outcome",
                "outcome_reason",
                "product",
                "product_name",
                "acked_at",
                "updated_at",
            ]
        )
        record_audit(
            action="scanner.event_acked",
            entity_type="scanner_event",
            entity_id=event.pk,
            actor=user,
            request=request,
            branch=event.branch,
            after={"outcome": outcome, "reason": event.outcome_reason},
        )
        return Response(event_payload(event))
