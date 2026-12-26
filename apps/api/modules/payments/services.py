"""The service layer for payments: initiation, cash capture and callbacks.

Every state change here is atomic with the records that explain it: a payment
row without its attempt row — or a completion without its webhook event — is
money that cannot be reconciled. The sales domain calls
``complete_cash_payment``; only ``views.py`` calls ``initiate_payment`` and
``handle_mpesa_callback``; callbacks and authenticated provider queries are
the only authorities for completing a provider-initiated M-Pesa payment.
Manual merchant confirmations are separate, explicitly attributed ledger entries.

Two rules from ADR-0012 shape this file:

- only provider-verified results transition a provider attempt to COMPLETED — never a client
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
from .models import MpesaReceiptLock, Payment, PaymentAttempt, WebhookEvent
from .privacy import callback_summary, safe_provider_payload

logger = logging.getLogger(__name__)

#: Ask the provider once the customer's prompt has had time to settle.
STK_RECONCILE_AFTER = timezone.timedelta(minutes=5)

# The attempt already records the exact rounded shilling amount sent to Daraja.
AMOUNT_TOLERANCE = Decimal("0.00")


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

    paid = sale.payments.filter(status=Payment.Status.COMPLETED).aggregate(total=Sum("amount"))[
        "total"
    ] or Decimal("0")
    return sale.total_amount - paid


def lock_mpesa_reference(reference):
    """Serialize receipt assignment across all three M-Pesa entry paths.

    Call within the ledger transaction. The lock lookup is canonical; the
    historical Payment lookup deliberately includes refunded payments and
    performs a case-insensitive match without changing their stored data.
    """
    reference = str(reference or "").strip().upper()
    if not reference or len(reference) > 64:
        raise ValueError("Invalid M-Pesa receipt reference.")
    MpesaReceiptLock.objects.get_or_create(reference=reference)
    MpesaReceiptLock.objects.select_for_update().get(pk=reference)
    return Payment.objects.filter(
        method=Payment.Method.MPESA, provider_reference__iexact=reference,
    )


def _receipt_conflict(payment, reference):
    return lock_mpesa_reference(reference).exclude(pk=payment.pk).exists()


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
    """An unanswered request blocks retries regardless of its age."""
    if Payment.objects.filter(
        sale=sale,
        method=Payment.Method.MPESA,
        status=Payment.Status.PENDING,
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
            attempt.status = Payment.Status.PENDING if exc.uncertain else Payment.Status.FAILED
            attempt.error = (
                "M-Pesa provider outcome uncertain" if exc.uncertain else "M-Pesa request refused"
            )
            attempt.request_payload = safe_provider_payload(exc.request_payload)
            attempt.response_payload = safe_provider_payload(exc.response_payload)
            attempt.save(update_fields=["status", "error", "request_payload", "response_payload"])

            locked_payment = (
                Payment.objects.select_for_update().select_related("sale").get(pk=payment.pk)
            )
            locked_payment.status = attempt.status
            locked_payment.save(update_fields=["status", "updated_at"])
            record_audit(
                action="payment.failed",
                entity_type="payment",
                entity_id=locked_payment.pk,
                after={
                    "sale": str(locked_payment.sale_id),
                    "method": locked_payment.method,
                    "error": attempt.error,
                },
            )
            if not exc.uncertain:
                release_mpesa_stock_reservation(sale=locked_payment.sale)
        raise

    with transaction.atomic():
        attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
        attempt.checkout_request_id = initiation.checkout_request_id
        attempt.request_payload = safe_provider_payload(initiation.request_payload)
        attempt.response_payload = safe_provider_payload(initiation.response_payload)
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
    return payment.attempts.exclude(checkout_request_id="").order_by("-attempt_number").first()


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
    summary = callback_summary(callback)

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
                    payload=summary,
                )
                # This is a deliberate duplicate decision, not an unfinished
                # callback. Persist its completion marker so the integrity
                # checker can distinguish it from an interrupted settlement.
                _mark_processed(provider.provider_name, callback.external_id)
                return {"processed": False, "duplicate": True, "status": settled.status}

            # Not a payment we asked for. Rejected, and never stored as a
            # webhook event: this table must not carry success semantics for
            # requests we did not issue (ADR-0012).
            raise PaymentCallbackError(
                "No pending payment matches this callback's CheckoutRequestID."
            )

        if callback.success and (
            callback.amount is None or not str(callback.provider_reference or "").strip()
            or len(str(callback.provider_reference).strip()) > 64
        ):
            raise PaymentCallbackError(
                "Successful callback must include the paid amount and receipt reference."
            )

        if not _record_webhook_event(
            provider_name=provider.provider_name,
            external_id=callback.external_id,
            payload=summary,
        ):
            # IntegrityError from the unique (provider, external_id)
            # constraint: a redelivery. Answer 200 without re-effecting
            # anything.
            return {"processed": False, "duplicate": True, "status": payment.status}

        mismatch = callback.success and not _amount_matches(payment, callback.amount)

        conflict = callback.success and _receipt_conflict(payment, callback.provider_reference)
        if conflict:
            payment.attempts.filter(checkout_request_id=callback.checkout_request_id).update(
                error="reconciliation_required: receipt already assigned"
            )
            audit_action = "payment.receipt_conflict"
        elif callback.success and not mismatch:
            payment.status = Payment.Status.COMPLETED
            payment.provider_reference = str(callback.provider_reference).strip().upper()
            payment.source = Payment.Source.API
            payment.save(update_fields=["status", "provider_reference", "source", "updated_at"])
            audit_action = "payment.completed"
        elif mismatch:
            # Money may have moved. Preserve the reservation and block retries
            # until reconciled; a successful provider query alone cannot explain
            # why this callback reported a different amount.
            payment.attempts.filter(checkout_request_id=callback.checkout_request_id).update(
                error="reconciliation_required: callback amount mismatch"
            )
            audit_action = "payment.amount_mismatch"
        else:
            # Only a provider-reported failure releases this reservation;
            # a disputed success above stays pending for reconciliation.
            payment.status = Payment.Status.FAILED
            payment.save(update_fields=["status", "updated_at"])
            release_mpesa_stock_reservation(sale=payment.sale, request=request)
            audit_action = "payment.failed"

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
                "result": "success" if callback.success else "failure",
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
    """Only the exact amount recorded on the provider attempt is proof."""
    if reported is None or not Decimal(reported).is_finite():
        return False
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
    if attempt is None or attempt.error.startswith("reconciliation_required:"):
        return payment

    result = provider.query(attempt.checkout_request_id)
    if not isinstance(result, dict):
        return payment
    if result.get("CheckoutRequestID", attempt.checkout_request_id) != attempt.checkout_request_id:
        return payment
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
            reference = str(result.get("MpesaReceiptNumber") or "").strip()
            if reference and (len(reference) > 64 or _receipt_conflict(payment, reference)):
                payment.attempts.filter(pk=attempt.pk).update(
                    error="reconciliation_required: receipt invalid or already assigned"
                )
                record_audit(
                    action="payment.receipt_conflict", entity_type="payment",
                    entity_id=payment.pk, request=request,
                    after={"status": payment.status, "source": "provider_query"},
                )
                return payment
            payment.status = Payment.Status.COMPLETED
            payment.provider_reference = reference
            payment.source = Payment.Source.API
            payment.save(update_fields=["status", "provider_reference", "source", "updated_at"])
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
                "result_code": code,
            },
        )
    return payment


def settle_pending_mpesa(*, payment, actor=None, request=None) -> Payment:
    """Query pending money; uncertainty never permits a second charge.

    Outages, absent credentials and missing request ids need reconciliation,
    not a fabricated failure or an automatic stock release.
    """
    try:
        provider = get_payment_provider()
    except ValueError:
        return payment
    if _attempt_for(payment) is None:
        return payment
    try:
        return reconcile_pending_payment(payment=payment, provider=provider, request=request)
    except (PaymentGatewayError, ValueError, TypeError):
        logger.warning("M-Pesa status poll failed for payment %s", payment.pk)
        return payment

