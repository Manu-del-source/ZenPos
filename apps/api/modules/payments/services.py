"""The service layer for payments: initiation, cash capture and callbacks.

Every state change here is atomic with the records that explain it: a payment
row without its attempt row — or a completion without its webhook event — is
money that cannot be reconciled. The sales domain calls
``complete_cash_payment``; only ``views.py`` calls ``initiate_payment`` and
``handle_mpesa_callback``, the latter being the one path allowed to mark a
payment COMPLETED.

Two rules from ADR-0012 shape this file:

- only a verified callback transitions a payment to COMPLETED — never a client
  message and never the caller of ``initiate_payment``;
- a redelivered callback is answered 200 without re-effecting anything, which
  is what the ``webhook_events`` unique constraint provides.
"""

import logging
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from modules.core.audit import record_audit
from modules.sales.services import restore_sale_stock

from .base import PaymentCallbackError, PaymentGatewayError, PaymentProvider
from .models import Payment, PaymentAttempt, WebhookEvent

logger = logging.getLogger(__name__)

#: A second STK push is refused while one is in flight, so a double-tap at the
#: till cannot bill the customer twice. Ported from the legacy Node service,
#: where ADR-0001 calls out that this check was worth keeping.
PENDING_STK_WINDOW = timezone.timedelta(minutes=5)

#: How long a PENDING STK request is left alone before polling asks Safaricom
#: for the truth. The customer's prompt is long expired by then, so a missing
#: callback is either late delivery or a lost message.
STK_RECONCILE_AFTER = timezone.timedelta(minutes=5)

#: The point at which an unverifiable payment stops holding stock. Reaching it
#: means the provider could not be asked (or would not answer), which is very
#: different from "the provider said no".
STK_HARD_TIMEOUT = timezone.timedelta(minutes=10)

#: Whole shillings are what STK push charges, so a callback amount may differ
#: from the sale total by the rounding. A whole shilling of slack covers that
#: and nothing else.
AMOUNT_TOLERANCE = Decimal("1.00")


def release_mpesa_stock_reservation(*, sale, actor=None, request=None) -> int:
    """Release stock reserved for an M-Pesa sale exactly once.

    A thin, well-named entry point onto the shared ledger restore, which is
    idempotent by construction: calling it twice restores nothing the second
    time.

    The one refusal: a sale with settled money. If any leg is COMPLETED, the
    shop is holding cash against these goods, and a silent release would let
    them be sold again against a partial payment. A partially-paid sale is
    corrected by a deliberate void, which refunds the settled legs and
    restores the stock in one audited move (``void_sale`` restores directly
    and is never blocked by this guard).
    """
    if Payment.objects.filter(sale=sale, status=Payment.Status.COMPLETED).exists():
        return 0
    return restore_sale_stock(
        sale=sale,
        actor=actor,
        request=request,
        reason="M-Pesa payment not completed",
        audit_action="stock.reservation_released",
    )


def get_payment_provider():
    """Build the M-Pesa adapter from the environment (ADR-0005).

    One construction site, so a credentials change is a configuration change
    and not a code hunt. A missing credential raises here, at the boundary of
    the payments domain, rather than mid-exchange.
    """
    from django.conf import settings

    from .mpesa import MpesaProvider

    return MpesaProvider(
        consumer_key=settings.MPESA_CONSUMER_KEY,
        consumer_secret=settings.MPESA_CONSUMER_SECRET,
        shortcode=settings.MPESA_SHORTCODE,
        passkey=settings.MPESA_PASSKEY,
        callback_url=settings.MPESA_CALLBACK_URL,
        environment=settings.MPESA_ENV,
        callback_secret=settings.MPESA_CALLBACK_SECRET,
    )


def outstanding_for(sale) -> Decimal:
    """How much of the sale is still unpaid, from the payment ledger.

    A sale can be settled in legs (a split: cash now, M-Pesa for the rest),
    so "is this sale paid" is a sum over its COMPLETED payments, never a flag.
    PENDING legs count as unpaid: the money is not in yet.
    """
    from django.db.models import Sum

    paid = (
        sale.payments.filter(status=Payment.Status.COMPLETED)
        .aggregate(total=Sum("amount"))["total"]
        or Decimal("0")
    )
    return sale.total_amount - paid


def complete_cash_payment(*, sale, amount, received_by) -> Payment:
    """Write a completed cash payment inside the caller's transaction.

    Called from the sale-creation flow, so there is nothing to initiate: cash
    handed over at the till is completed money. The caller owns the atomic
    block; this function deliberately does not open one, so the payment rolls
    back with the sale if anything in that block fails.
    """
    return Payment.objects.create(
        sale=sale,
        method=Payment.Method.CASH,
        amount=amount,
        status=Payment.Status.COMPLETED,
        received_by=received_by,
    )


def assert_no_pending_stk(sale) -> None:
    """Refuse a second STK push while one is young and unanswered.

    The window bounds the harm of a stale PENDING row: a customer who never
    entered their PIN is free to be asked again after it expires.
    """
    stale = timezone.now() - PENDING_STK_WINDOW
    if Payment.objects.filter(
        sale=sale,
        method=Payment.Method.MPESA,
        status=Payment.Status.PENDING,
        created_at__gte=stale,
    ).exists():
        raise PaymentGatewayError(
            "A payment request for this sale is already pending on the customer's phone."
        )


def initiate_payment(*, payment, phone: str, provider: PaymentProvider) -> Payment:
    """Start provider I/O outside a database transaction.

    The attempt is durably created first. Network latency therefore cannot hold
    database locks, and a provider failure can be recorded in a new short
    transaction without rolling back the attempt that explains the exchange.
    """
    # Serialize attempt numbering for this payment, then release the lock before
    # making the network request. The unique constraint is the final guard.
    with transaction.atomic():
        locked_payment = (
            Payment.objects.select_for_update().select_related("sale").get(pk=payment.pk)
        )
        attempt_number = PaymentAttempt.objects.filter(payment=locked_payment).count() + 1
        attempt = PaymentAttempt.objects.create(
            payment=locked_payment,
            attempt_number=attempt_number,
            provider=provider.provider_name,
            checkout_request_id="",
            request_payload={},
            response_payload={},
            provider_amount=locked_payment.amount,
            status=Payment.Status.PENDING,
        )

    # IMPORTANT: never wrap provider I/O in transaction.atomic(). If this
    # request is slow, the attempt already exists and no database transaction
    # or row lock is held while waiting on the provider.
    try:
        initiation = provider.initiate(payment=payment, phone=phone)
    except PaymentGatewayError as exc:
        with transaction.atomic():
            attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
            attempt.status = Payment.Status.FAILED
            attempt.error = str(exc)[:255]
            attempt.request_payload = exc.request_payload or {}
            attempt.response_payload = exc.response_payload or {}
            attempt.save(
                update_fields=["status", "error", "request_payload", "response_payload"]
            )

            locked_payment = (
                Payment.objects.select_for_update().select_related("sale").get(pk=payment.pk)
            )
            locked_payment.status = Payment.Status.FAILED
            locked_payment.save(update_fields=["status", "updated_at"])
            record_audit(
                action="payment.failed",
                entity_type="payment",
                entity_id=locked_payment.pk,
                after={
                    "sale": str(locked_payment.sale_id),
                    "method": locked_payment.method,
                    "error": str(exc)[:255],
                },
            )
            release_mpesa_stock_reservation(sale=locked_payment.sale)
        raise

    with transaction.atomic():
        attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
        attempt.checkout_request_id = initiation.checkout_request_id
        attempt.request_payload = initiation.request_payload
        attempt.response_payload = initiation.response_payload
        attempt.provider_amount = initiation.provider_amount
        attempt.save(
            update_fields=[
                "checkout_request_id",
                "request_payload",
                "response_payload",
                "provider_amount",
            ]
        )
        record_audit(
            action="payment.initiated",
            entity_type="payment",
            entity_id=payment.pk,
            after={
                "sale": str(payment.sale_id),
                "method": payment.method,
                "provider": provider.provider_name,
                "checkout_request_id": initiation.checkout_request_id,
            },
        )

    payment.refresh_from_db()
    return payment

def _attempt_for(payment) -> PaymentAttempt | None:
    """The attempt that carries the provider's request id, newest first."""
    return (
        payment.attempts.exclude(checkout_request_id="")
        .order_by("-attempt_number")
        .first()
    )


def expected_provider_amount(payment) -> Decimal:
    """What we asked the provider to charge, in whole shillings.

    The attempt's ``provider_amount`` is what was actually sent (STK push
    charges whole shillings), which is the number a callback should echo. The
    payment total is the fallback for a payment with no attempt row.
    """
    attempt = _attempt_for(payment)
    if attempt is not None and attempt.provider_amount is not None:
        return attempt.provider_amount
    return payment.amount


def sync_attempt_outcome(payment) -> None:
    """Mirror a payment's settled status onto the attempt that decided it.

    The attempt ledger exists so reconciliation can answer what was asked of
    the provider and what happened; an attempt that still says PENDING on a
    settled payment is exactly the row reconciliation cannot trust. Called
    from every path that settles a PENDING payment: the callback, the
    provider query and the void that abandons it.
    """
    attempt = _attempt_for(payment)
    if attempt is not None and attempt.status != payment.status:
        attempt.status = payment.status
        attempt.save(update_fields=["status"])


def _record_webhook_event(*, provider_name: str, external_id: str, payload) -> bool:
    """Store the callback, answering ``False`` if it was already stored.

    Uniqueness is the database's job: the ``(provider, external_id)``
    constraint is what makes two concurrent redeliveries safe, and the nested
    atomic block is a savepoint so losing that race does not poison the
    surrounding transaction.
    """
    try:
        with transaction.atomic():
            WebhookEvent.objects.create(
                provider=provider_name,
                external_id=external_id,
                payload=payload,
            )
    except IntegrityError:
        return False
    return True


def handle_mpesa_callback(*, provider: PaymentProvider, payload, request=None) -> dict:
    """Process one M-Pesa callback: verify, de-duplicate, complete.

    Trust is layered (ADR-0012): the caller has already matched the secret URL
    segment; here the ``CheckoutRequestID`` must match an attempt we issued,
    the amount must match what we asked for, and the ``webhook_events`` unique
    constraint makes a redelivery a no-op that still answers 200 — Safaricom
    retries non-200 responses, which is correct for real failures but would
    duplicate work on mere redelivery.

    A callback for a payment that already settled (because polling reconciled
    it first, say) is answered 200 as a duplicate rather than rejected, so
    Safaricom does not retry a decision that was already made.

    Returns a small result dict for the view: ``{"processed": bool,
    "duplicate": bool, "status": str}``.
    """
    callback = provider.handle_callback(payload)

    if not callback.checkout_request_id:
        raise PaymentCallbackError("Callback carries no CheckoutRequestID.")

    # De-duplication first: a redelivery of an *already-processed* callback has
    # no PENDING payment left to match (it is COMPLETED or FAILED by now), and
    # rejecting it would make Safaricom retry forever. The external id already
    # in ``webhook_events`` proves this exact callback was handled, so it is
    # answered 200 without re-effecting anything. Uniqueness is enforced by the
    # database constraint; the SELECT here is only the fast path.
    if WebhookEvent.objects.filter(
        provider=provider.provider_name, external_id=callback.external_id
    ).exists():
        return {"processed": False, "duplicate": True, "status": ""}

    with transaction.atomic():
        # The only transition to COMPLETED in the system happens below, and
        # only for a PENDING payment whose attempt we issued. ``select_for_update``
        # serialises a callback against a genuine redelivery arriving
        # concurrently.
        payment = (
            Payment.objects.select_for_update()
            .filter(
                method=Payment.Method.MPESA,
                status=Payment.Status.PENDING,
                attempts__checkout_request_id=callback.checkout_request_id,
            )
            .select_related("sale")
            .first()
        )
        if payment is None:
            settled = (
                Payment.objects.filter(
                    method=Payment.Method.MPESA,
                    attempts__checkout_request_id=callback.checkout_request_id,
                )
                .exclude(status=Payment.Status.PENDING)
                .first()
            )
            if settled is not None:
                # We already know the outcome (a poll reconciled it, or an
                # earlier copy of this callback arrived). Answer 200: there is
                # nothing left to decide.
                _record_webhook_event(
                    provider_name=provider.provider_name,
                    external_id=callback.external_id,
                    payload=payload,
                )
                return {"processed": False, "duplicate": True, "status": settled.status}

            # Not a payment we asked for. Rejected, and never stored as a
            # webhook event: this table must not carry success semantics for
            # requests we did not issue (ADR-0012).
            raise PaymentCallbackError(
                "No pending payment matches this callback's CheckoutRequestID."
            )

        if not _record_webhook_event(
            provider_name=provider.provider_name,
            external_id=callback.external_id,
            payload=payload,
        ):
            # IntegrityError from the unique (provider, external_id)
            # constraint: a redelivery. Answer 200 without re-effecting
            # anything.
            return {"processed": False, "duplicate": True, "status": payment.status}

        mismatch = callback.success and not _amount_matches(payment, callback.amount)

        if callback.success and not mismatch:
            payment.status = Payment.Status.COMPLETED
            payment.provider_reference = callback.provider_reference
            payment.save(update_fields=["status", "provider_reference", "updated_at"])
            audit_action = "payment.completed"
        else:
            # A success we cannot account for fails closed, so a mis-reported
            # amount never enters the paid ledger; the audit row keeps the
            # evidence for whoever reconciles the till. A provider-reported
            # failure releases the reservation it was holding.
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status", "updated_at"])
            release_mpesa_stock_reservation(sale=payment.sale, request=request)
            audit_action = "payment.amount_mismatch" if mismatch else "payment.failed"

        _mark_processed(provider.provider_name, callback.external_id)
        sync_attempt_outcome(payment)

        if payment.status == Payment.Status.COMPLETED:
            # Points follow the money: the sale is fully paid by this leg,
            # whatever other legs there are. Idempotent per sale.
            from modules.loyalty.services import award_sale_points_if_paid

            award_sale_points_if_paid(payment.sale, request=request)

        record_audit(
            action=audit_action,
            entity_type="payment",
            entity_id=payment.pk,
            request=request,
            before={"status": Payment.Status.PENDING},
            after={
                "status": payment.status,
                "provider_reference": payment.provider_reference or callback.provider_reference,
                "result": callback.result_desc,
                # Present only on a mismatch, where it is the whole point.
                **(
                    {
                        "expected_amount": str(expected_provider_amount(payment)),
                        "reported_amount": (
                            None if callback.amount is None else str(callback.amount)
                        ),
                    }
                    if mismatch
                    else {}
                ),
            },
        )

    return {"processed": True, "duplicate": False, "status": payment.status}


def _amount_matches(payment, reported: Decimal | None) -> bool:
    """Whether the provider's reported amount is the one we asked for.

    A callback that carries no amount (some sandbox responses omit it) is not
    treated as a mismatch: the request id and the secret URL have already
    established this is our payment, and refusing to complete on a missing
    optional field would strand a real payment.
    """
    if reported is None:
        return True
    expected = expected_provider_amount(payment)
    return abs(Decimal(reported) - Decimal(expected)) <= AMOUNT_TOLERANCE


def _mark_processed(provider_name: str, external_id: str) -> None:
    WebhookEvent.objects.filter(provider=provider_name, external_id=external_id).update(
        processed_at=timezone.now()
    )


def reconcile_pending_payment(*, payment, provider, request=None) -> Payment:
    """Ask the provider what really happened to a pending STK request.

    A lost callback is the dangerous case, not the abandoned one: the money may
    already have moved while our row still says PENDING, and the retry that
    follows would charge the customer twice. Safaricom's own status query is
    the only authority that can settle it, so polling calls it before any
    retry is allowed.

    Returns the payment, refreshed. A provider that cannot be reached leaves
    the payment PENDING — unknowable is not the same as failed.
    """
    attempt = _attempt_for(payment)
    if attempt is None:
        return payment

    result = provider.query(attempt.checkout_request_id)
    result_code = result.get("ResultCode")
    if result_code is None:
        # 500.001.1001 and friends: the request is not settled yet.
        return payment

    try:
        code = int(result_code)
    except (TypeError, ValueError):
        return payment

    with transaction.atomic():
        payment = Payment.objects.select_for_update().select_related("sale").get(pk=payment.pk)
        if payment.status != Payment.Status.PENDING:
            # Something else settled it while the provider was being asked.
            return payment

        if code == 0:
            payment.status = Payment.Status.COMPLETED
            payment.provider_reference = str(result.get("MpesaReceiptNumber") or "")
            payment.save(update_fields=["status", "provider_reference", "updated_at"])
            audit_action = "payment.completed"
        else:
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status", "updated_at"])
            release_mpesa_stock_reservation(sale=payment.sale, request=request)
            audit_action = "payment.failed"

        sync_attempt_outcome(payment)

        if payment.status == Payment.Status.COMPLETED:
            # A lost callback that the provider's query recovers is a payment
            # that really happened: points follow it, exactly as on the
            # callback path (same idempotent check).
            from modules.loyalty.services import award_sale_points_if_paid

            award_sale_points_if_paid(payment.sale, request=request)

        record_audit(
            action=audit_action,
            entity_type="payment",
            entity_id=payment.pk,
            request=request,
            before={"status": Payment.Status.PENDING},
            after={
                "status": payment.status,
                "source": "provider_query",
                "provider_reference": payment.provider_reference,
                "result": str(result.get("ResultDesc", ""))[:255],
            },
        )
    return payment


def settle_pending_mpesa(*, payment, actor=None, request=None) -> Payment:
    """Ask the provider what happened to a stale PENDING STK payment.

    Shared by the POS poll (``PaymentViewSet._reconcile``) and the
    ``reap_stale_mpesa`` command, so a payment gets the same decision no
    matter who is asking. The provider is the authority: its query settles
    what it knows, and a "not settled yet" answer leaves the payment PENDING
    - a timeout is never forced over the provider's own word. The hard
    timeout applies only when the provider cannot be asked at all
    (credentials absent, no attempt carrying a request id to query, network
    down): the payment is FAILED, the stock reservation is released and the
    audit row says why, all in one transaction. Neither path can mark a
    payment COMPLETED on a poll's say-so; that stays the callback's job, and
    the query's inside ``reconcile_pending_payment``.
    """
    try:
        provider = get_payment_provider()
    except ValueError:
        provider = None

    if provider is not None and _attempt_for(payment) is not None:
        try:
            payment = reconcile_pending_payment(payment=payment, provider=provider, request=request)
            if payment.status != Payment.Status.PENDING:
                return payment
            # Reachable and asked: the provider still has the request in
            # flight. Trust its word — a later poll or sweep asks again.
            return payment
        except Exception:
            # A status poll must never crash its caller (a poll must not 500,
            # a sweep must not die mid-run); the timeout below is the safety
            # net.
            logger.exception("M-Pesa status poll failed for payment %s", payment.pk)

    # Everything from here is "the provider could not be asked": no
    # credentials, no attempt carrying a request id to query (an initiation
    # that crashed before it reached Safaricom), or a query that blew up.

    if payment.created_at <= timezone.now() - STK_HARD_TIMEOUT:
        with transaction.atomic():
            # Re-read under lock: a callback may have settled the payment
            # between the caller's SELECT and now, and COMPLETED must never
            # be clobbered by a timeout.
            payment = Payment.objects.select_for_update().get(pk=payment.pk)
            if payment.status != Payment.Status.PENDING:
                return payment
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status", "updated_at"])
            sync_attempt_outcome(payment)
            release_mpesa_stock_reservation(sale=payment.sale, request=request)
            record_audit(
                action="payment.timed_out",
                entity_type="payment",
                entity_id=payment.pk,
                actor=actor,
                request=request,
                before={"status": Payment.Status.PENDING},
                after={"status": payment.status},
            )
            payment.refresh_from_db()
    return payment

