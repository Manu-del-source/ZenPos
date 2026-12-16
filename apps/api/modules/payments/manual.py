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


@transaction.atomic
def confirm_manual_mpesa(*, sale, account_id, receipt, amount, user, request):
    sale = Sale.objects.select_for_update().get(pk=sale.pk)
    if not sale.organization_id or (
        sale.organization_id != user.organization_id or sale.cashier_id != user.pk
    ):
        raise PermissionDenied("Only the cashier who created this sale can confirm its payment.")
    if sale.status != Sale.Status.COMPLETED or sale.payment_method not in (
        Sale.PaymentMethod.MPESA, Sale.PaymentMethod.SPLIT,
    ):
        raise ValidationError({"sale": "Choose an active M-Pesa or split sale."})
    account = MerchantTillAccount.objects.select_for_update().filter(
        pk=account_id, organization_id=sale.organization_id,
        environment=MerchantTillAccount.Environment.PRODUCTION,
    ).first()
    if account is None or (account.branch_id and account.branch_id != sale.branch_id):
        raise NotFound("Merchant account unavailable for this sale.")
    recorded = lock_mpesa_reference(receipt).first()
    if recorded is not None:
        if (
            recorded.sale_id == sale.pk and recorded.manual_mpesa_account_id == account.pk
            and recorded.amount == amount and recorded.status == Payment.Status.COMPLETED
        ):
            return recorded, False
        raise ValidationError({"receipt": "Receipt already recorded; ask a supervisor to review."})
    if not account.is_active or not account.manual_confirmation_enabled:
        raise ValidationError({"account": "Manual confirmation is not enabled for this account."})
    if not sale.branch_id or not sale.cash_session_id:
        raise ValidationError({"sale": "Open a till shift and create the sale at that till first."})
    session = CashSession.objects.select_for_update().get(pk=sale.cash_session_id)
    if (
        session.status != CashSession.Status.OPEN or session.opened_by_id != user.pk
        or session.branch_id != sale.branch_id or session.organization_id != sale.organization_id
    ):
        raise ValidationError({"sale": "This sale must belong to your own open till shift."})
    # If an API-confirmed Till transaction has arrived, keep it in the verified
    # workflow instead of manufacturing a parallel staff-attested record.
    if IncomingTillTransaction.objects.filter(receipt_number__iexact=receipt).exists():
        raise ValidationError({"receipt": "An incoming provider receipt exists; reconcile it."})
    try:
        assert_no_pending_stk(sale)
        outstanding = outstanding_for(sale)
        if outstanding <= 0 or amount != outstanding:
            raise ValidationError({
                "amount": f"Confirm the exact outstanding amount: {outstanding}.",
            })
        reserve_sale_stock(sale=sale, actor=user, request=request, reason="Manual merchant payment")
    except PaymentGatewayError as exc:
        raise ValidationError({"sale": str(exc)}) from exc
    payment = Payment.objects.create(
        sale=sale, method=Payment.Method.MPESA, amount=outstanding,
        status=Payment.Status.COMPLETED, currency="KES", provider_reference=receipt,
        received_by=user, manual_mpesa_account=account,
    )
    record_audit(
        action="payment.manual_mpesa_confirmed", entity_type="payment", entity_id=payment.pk,
        actor=user, request=request, branch=sale.branch,
        after={
            "sale": str(sale.pk), "receipt": receipt, "amount": str(outstanding),
            "merchant_account": str(account.pk), "source": "merchant_staff_attestation",
        },
    )
    award_sale_points_if_paid(sale, actor=user, request=request)
    return payment, True


@transaction.atomic
def reconcile_manual_mpesa(*, payment, user, receipt, amount, request):
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if not payment.manual_mpesa_account_id:
        raise ValidationError({"payment": "Only manually confirmed payments require this review."})
    if payment.received_by_id == user.pk:
        raise PermissionDenied("A different authorized reviewer must reconcile this payment.")
    if payment.provider_reference != receipt.strip().upper() or payment.amount != amount:
        raise ValidationError({"receipt": "Statement receipt and amount must match the payment."})
    if payment.manual_reconciled_at is not None:
        return payment
    payment.manual_reconciled_by = user
    payment.manual_reconciled_at = timezone.now()
    payment.save(update_fields=["manual_reconciled_by", "manual_reconciled_at", "updated_at"])
    record_audit(
        action="payment.manual_mpesa_statement_reviewed", entity_type="payment",
        entity_id=payment.pk, actor=user, request=request, branch=payment.sale.branch,
        after={"source": "merchant_statement_review", "amount": str(payment.amount)},
    )
    return payment
