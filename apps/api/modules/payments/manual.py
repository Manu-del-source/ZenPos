"""Staff-attested M-Pesa settlement; deliberately separate from provider verification."""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from modules.branches.models import CashSession
from modules.core.audit import record_audit
from modules.loyalty.services import award_sale_points_if_paid
from modules.sales.models import Sale
from modules.sales.services import reserve_sale_stock

from .base import PaymentGatewayError
from .models import IncomingTillTransaction, MerchantTillAccount, Payment
from .services import assert_no_pending_stk, lock_mpesa_reference, outstanding_for


def _manual_account(sale, account_id):
    """Legacy explicit attribution, or one unambiguous configured account.

    A merchant account is optional metadata, not a gate for recording money
    already received on the business's own phone.
    """
    accounts = MerchantTillAccount.objects.select_for_update().filter(
        organization_id=sale.organization_id,
        environment=MerchantTillAccount.Environment.PRODUCTION,
    )
    if account_id is not None:
        account = accounts.filter(pk=account_id).first()
        if account is None or (account.branch_id and account.branch_id != sale.branch_id):
            raise NotFound("Merchant account unavailable for this sale.")
        if not account.is_active or not account.manual_confirmation_enabled:
            raise ValidationError(
                {"account": "Manual confirmation is not enabled for this account."}
            )
        return account

    accounts = accounts.filter(is_active=True, manual_confirmation_enabled=True)
    branch_accounts = list(accounts.filter(branch_id=sale.branch_id)[:2])
    if branch_accounts:
        return branch_accounts[0] if len(branch_accounts) == 1 else None
    global_accounts = list(accounts.filter(branch__isnull=True)[:2])
    return global_accounts[0] if len(global_accounts) == 1 else None


def _reference_conflict(receipt, payment=None):
    if not receipt:
        return
    recorded = lock_mpesa_reference(receipt)
    if payment is not None:
        recorded = recorded.exclude(pk=payment.pk)
    if recorded.exists():
        raise ValidationError({"receipt": "Receipt already recorded; ask a supervisor to review."})
    if IncomingTillTransaction.objects.filter(receipt_number__iexact=receipt).exists():
        raise ValidationError({"receipt": "An incoming provider receipt exists; reconcile it."})


def _record_reference(payment, receipt, user, request):
    """Attach an optional reference once, without changing the original payment."""
    _reference_conflict(receipt, payment)
    payment.provider_reference = receipt
    payment.save(update_fields=["provider_reference", "updated_at"])
    record_audit(
        action="payment.manual_mpesa_reference_recorded", entity_type="payment",
        entity_id=payment.pk, actor=user, request=request, branch=payment.sale.branch,
        after={"sale": str(payment.sale_id), "receipt": receipt, "source": Payment.Source.MANUAL},
    )


@transaction.atomic
def confirm_manual_mpesa(*, sale, account_id=None, receipt="", amount, user, request):
    sale = Sale.objects.select_for_update().get(pk=sale.pk)
    if not sale.organization_id or (
        sale.organization_id != user.organization_id or sale.cashier_id != user.pk
    ):
        raise PermissionDenied("Only the cashier who created this sale can confirm its payment.")
    if sale.status != Sale.Status.COMPLETED or sale.payment_method not in (
        Sale.PaymentMethod.MPESA, Sale.PaymentMethod.SPLIT,
    ):
        raise ValidationError({"sale": "Choose an active M-Pesa or split sale."})
    if not sale.branch_id or not sale.till_id or not sale.cash_session_id:
        raise ValidationError({"sale": "Open a till shift and create the sale at that till first."})
    session = CashSession.objects.select_for_update().get(pk=sale.cash_session_id)
    if (
        session.status != CashSession.Status.OPEN or session.opened_by_id != user.pk
        or session.branch_id != sale.branch_id or session.organization_id != sale.organization_id
        or session.till_id != sale.till_id
    ):
        raise ValidationError({"sale": "This sale must belong to your own open till shift."})

    receipt = (receipt or "").strip().upper()
    recorded = sale.payments.filter(
        Payment.manual_confirmation_filter(), method=Payment.Method.MPESA,
        status__in=(Payment.Status.COMPLETED, Payment.Status.REFUNDED),
    ).first()
    if recorded is not None:
        if recorded.status != Payment.Status.COMPLETED or recorded.amount != amount:
            raise ValidationError(
                {"sale": "A manual M-Pesa payment is already recorded for this sale."}
            )
        if recorded.received_by_id != user.pk or (
            account_id is not None and recorded.manual_mpesa_account_id not in (None, account_id)
        ):
            raise ValidationError(
                {"sale": "This payment was already recorded by another allocation."}
            )
        if recorded.provider_reference and receipt and recorded.provider_reference != receipt:
            raise ValidationError(
                {"receipt": "A different receipt is already recorded for this sale."}
            )
        if receipt and not recorded.provider_reference:
            _record_reference(recorded, receipt, user, request)
        return recorded, False

    account = _manual_account(sale, account_id)
    _reference_conflict(receipt)
    try:
        assert_no_pending_stk(sale)
        outstanding = outstanding_for(sale)
        if outstanding <= 0:
            raise ValidationError({"sale": "This sale is already fully paid."})
        if amount > outstanding:
            raise ValidationError(
                {"amount": f"That amount exceeds the outstanding balance of {outstanding}."}
            )
        if sale.payment_method != Sale.PaymentMethod.SPLIT and amount != outstanding:
            raise ValidationError(
                {"amount": f"Insufficient payment. The outstanding balance is {outstanding}."}
            )
        reserve_sale_stock(sale=sale, actor=user, request=request, reason="Manual merchant payment")
    except PaymentGatewayError as exc:
        raise ValidationError({"sale": str(exc)}) from exc
    payment = Payment.objects.create(
        sale=sale, method=Payment.Method.MPESA, amount=amount,
        status=Payment.Status.COMPLETED, currency="KES", provider_reference=receipt,
        received_by=user, manual_mpesa_account=account, source=Payment.Source.MANUAL,
    )
    record_audit(
        action="payment.manual_mpesa_confirmed", entity_type="payment", entity_id=payment.pk,
        actor=user, request=request, branch=sale.branch,
        after={
            "sale": str(sale.pk), "receipt": receipt, "amount": str(amount),
            "method": Payment.Method.MPESA,
            "merchant_account": str(account.pk) if account else None,
            "source": "merchant_staff_attestation", "payment_source": Payment.Source.MANUAL,
            "cashier": str(user.pk), "branch": str(sale.branch_id), "till": str(sale.till_id),
            "shift": str(sale.cash_session_id),
        },
    )
    award_sale_points_if_paid(sale, actor=user, request=request)
    return payment, True


@transaction.atomic
def reconcile_manual_mpesa(*, payment, user, receipt="", amount, request):
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if not payment.is_manual_confirmation:
        raise ValidationError({"payment": "Only manually confirmed payments require this review."})
    if payment.received_by_id == user.pk:
        raise PermissionDenied("A different authorized reviewer must reconcile this payment.")
    receipt = (receipt or "").strip().upper()
    if payment.amount != amount or (
        payment.provider_reference and payment.provider_reference != receipt
    ):
        raise ValidationError({"receipt": "Statement receipt and amount must match the payment."})
    if payment.manual_reconciled_at is not None:
        if receipt and not payment.provider_reference:
            raise ValidationError(
                {"receipt": "This payment has already been reviewed without a reference."}
            )
        return payment
    if not payment.provider_reference and receipt:
        _record_reference(payment, receipt, user, request)
    payment.manual_reconciled_by = user
    payment.manual_reconciled_at = timezone.now()
    payment.save(update_fields=["manual_reconciled_by", "manual_reconciled_at", "updated_at"])
    record_audit(
        action="payment.manual_mpesa_statement_reviewed", entity_type="payment",
        entity_id=payment.pk, actor=user, request=request, branch=payment.sale.branch,
        after={
            "source": "merchant_statement_review", "amount": str(payment.amount),
            "receipt": payment.provider_reference,
        },
    )
    return payment
