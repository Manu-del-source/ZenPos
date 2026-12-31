"""Sale lifecycle: giving stock back, and voiding a sale.

Two flows return stock to the shelf, and both must happen **exactly once**:

* a failed or unanswered M-Pesa payment releases the reservation it held
  (``payments.services.release_mpesa_stock_reservation`` calls in here);
* a voided sale restores whatever it took — the reservation for an unpaid
  M-Pesa sale, or the final deduction for a cash sale.

Idempotency cannot live in the caller. A callback can be redelivered, a
supervisor can double-tap, and a retried request can arrive twice, so it is
derived from the ledger itself: everything a sale took is a negative
``StockAdjustment`` whose notes begin with the sale number, everything given
back is a positive row under the same prefix, and only the difference is
outstanding. Re-running the restore with nothing outstanding is a no-op.
"""

from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from modules.core.audit import record_audit
from modules.inventory.models import StockAdjustment

from .models import Sale


def sale_note_prefix(sale) -> str:
    """The notes prefix shared by every stock movement belonging to a sale."""
    return f"Sale {sale.sale_number}"


def _movements_for_sale(sale):
    """``(taken_by_product, restored_by_product)`` as UUID -> positive ints.

    Rows are matched on the sale number *and* the separator that sale creation
    writes, so ``SALE-1`` never picks up movements belonging to ``SALE-12``.
    """
    prefix = sale_note_prefix(sale)
    rows = StockAdjustment.objects.filter(notes=prefix) | StockAdjustment.objects.filter(
        notes__startswith=f"{prefix} -"
    )

    taken: dict = defaultdict(int)
    restored: dict = defaultdict(int)
    for row in rows.only("product_id", "quantity"):
        if row.quantity < 0:
            taken[row.product_id] += -row.quantity
        else:
            restored[row.product_id] += row.quantity
    return taken, restored


def outstanding_stock_for_sale(sale) -> int:
    """How much stock this sale still owes the shelf, across all its lines."""
    taken, restored = _movements_for_sale(sale)
    return sum(
        max(0, quantity - restored.get(product_id, 0)) for product_id, quantity in taken.items()
    )


@transaction.atomic
def restore_sale_stock(
    *,
    sale,
    actor=None,
    request=None,
    reason: str = "",
    audit_action: str = "stock.restored",
) -> int:
    """Return everything the sale still owes, exactly once, and report how much.

    The sale row is locked for the duration, so two concurrent restores (a
    callback and a supervisor's void, say) cannot both read the same
    outstanding quantity and both apply it.
    """
    sale = Sale.objects.select_for_update().get(pk=sale.pk)
    taken, restored = _movements_for_sale(sale)

    released = 0
    for product_id, quantity in taken.items():
        owed = quantity - restored.get(product_id, 0)
        if owed <= 0:
            continue

        # Imported here rather than at module level: catalog sits above sales in
        # the dependency order, and the import direction rule is worth keeping
        # honest even where Python would allow the shortcut.
        from modules.catalog.models import Product
        from modules.inventory.models import InventoryMovement
        from modules.inventory.services import apply_stock_movement

        product = Product.objects.select_for_update().get(pk=product_id)
        apply_stock_movement(
            product=product,
            quantity=owed,
            movement_type=InventoryMovement.MovementType.RETURN,
            organization=sale.organization,
            branch=sale.branch,
            business_unit=sale.business_unit,
            reference_type="sale",
            reference_id=f"{sale.pk}:restore",
            actor=actor,
            notes=f"{sale_note_prefix(sale)} - stock restored ({reason or 'released'})",
            request=request,
            legacy_adjustment_type=StockAdjustment.AdjustmentType.RETURN,
        )
        released += owed

    if released:
        record_audit(
            action=audit_action,
            entity_type="sale",
            entity_id=sale.pk,
            actor=actor,
            request=request,
            after={"sale": sale.sale_number, "quantity": released, "reason": reason},
        )
    return released


@transaction.atomic
def reserve_sale_stock(*, sale, actor=None, request=None, reason: str = "") -> int:
    """Put a sale's stock back on hold when it is not held any more.

    The mirror of :func:`restore_sale_stock`, and the reason it is needed: a
    customer whose STK prompt fails is not refused a second try. The failed
    attempt gave the stock back, so a retry that only re-pushed the payment
    would complete a sale whose shelf movement had already been reversed — the
    shop would have taken the money and still show the item as sellable.

    Only lines the sale is no longer holding are taken, so re-running this is
    harmless, and a sale with no outstanding shortfall (the first attempt, or a
    sale already deducted) is left untouched. Stock that is no longer there is
    a refusal, not an oversell: the caller must not push a payment for goods
    the shop cannot hand over.
    """
    from modules.payments.base import PaymentGatewayError
    from modules.payments.models import Payment

    sale = Sale.objects.select_for_update().get(pk=sale.pk)
    if sale.status == Sale.Status.VOIDED:
        raise PaymentGatewayError("This sale has been voided.")

    if Payment.objects.filter(sale=sale, status=Payment.Status.COMPLETED).exists():
        # Settled money owns its deduction; nothing to re-hold.
        return 0

    taken, restored = _movements_for_sale(sale)
    if not taken:
        return 0

    from modules.catalog.models import Product

    held = 0
    for product_id, quantity in taken.items():
        if quantity - restored.get(product_id, 0) > 0:
            continue  # still held
        from modules.inventory.models import InventoryMovement
        from modules.inventory.services import apply_stock_movement

        product = Product.objects.select_for_update().get(pk=product_id)
        if not product.track_inventory:
            continue
        if product.stock_level < quantity:
            raise PaymentGatewayError(
                f"Insufficient stock for {product.name}. Available: {product.stock_level}."
            )
        apply_stock_movement(
            product=product,
            quantity=-quantity,
            movement_type=InventoryMovement.MovementType.SALE,
            organization=sale.organization,
            branch=sale.branch,
            business_unit=sale.business_unit,
            reference_type="sale",
            reference_id=f"{sale.pk}:reserve",
            actor=actor,
            notes=(
                f"{sale_note_prefix(sale)} - M-Pesa pending reservation"
                + (f" ({reason})" if reason else "")
            ),
            request=request,
            legacy_adjustment_type=StockAdjustment.AdjustmentType.ADJUST,
        )
        record_audit(
            action="stock.reserved",
            entity_type="product",
            entity_id=product.pk,
            actor=actor,
            request=request,
            after={"stock_level": product.stock_level, "sale": sale.sale_number},
        )
        held += quantity

    return held


def _require_refund_authority(actor, sale, request):
    """Check the signed-in operator at the original sale branch before moving money."""
    from rest_framework.exceptions import PermissionDenied

    from modules.accounts.models import Employee
    from modules.accounts.permissions import (
        user_has_permission_at_branch,
        user_may_operate_at_branch,
    )

    if (
        not getattr(actor, "is_active", False)
        or (request is not None and request.user.pk != actor.pk)
        or (not actor.is_superuser and actor.organization_id != sale.organization_id)
        or Employee.objects.filter(user=actor).exclude(status=Employee.Status.ACTIVE).exists()
        or not user_may_operate_at_branch(actor, sale.branch_id)
        or not user_has_permission_at_branch(actor, "sales.refund", sale.branch_id)
    ):
        raise PermissionDenied("Refund permission required at the original sale branch.")


@transaction.atomic
def void_sale(*, sale, actor, reason: str = "", request=None) -> Sale:
    """Cancel a completed sale and make the money and the shelf agree again.

    A sale that was never paid releases its reservation; a sale that was paid
    is a refund, so every COMPLETED payment is marked ``REFUNDED`` rather than
    deleted — the money movement stays explainable. Payments still in flight
    must resolve before voiding: a local cancellation cannot cancel the STK prompt.

    Voiding an already-voided sale is a no-op that returns the same row: the
    ledger restore below and the status check both make that safe.
    """
    from decimal import Decimal

    from modules.payments.models import Payment

    sale = Sale.objects.select_for_update().get(pk=sale.pk)
    if sale.status == Sale.Status.VOIDED:
        return sale
    if sale.branch_id is not None:
        from modules.branches.models import Branch
        from modules.branches.zreports import ensure_sale_date_not_finalized

        branch = (
            Branch.objects.select_for_update()
            .select_related("organization")
            .get(pk=sale.branch_id)
        )
        ensure_sale_date_not_finalized(branch, sale)

    payments = Payment.objects.filter(sale=sale)
    if payments.filter(method=Payment.Method.MPESA, status=Payment.Status.PENDING).exists():
        from rest_framework.exceptions import ValidationError

        raise ValidationError(
            {
                "payment": (
                    "M-Pesa is still pending. Verify or reconcile it before voiding; "
                    "a local void cannot cancel an STK prompt."
                )
            }
        )
    if payments.filter(method=Payment.Method.MPESA, status=Payment.Status.COMPLETED).exists():
        from rest_framework.exceptions import ValidationError

        raise ValidationError(
            {"payment": "A settled M-Pesa payment requires a verified reversal before voiding."}
        )

    from .models import SaleReturn

    if SaleReturn.objects.filter(sale=sale, status=SaleReturn.Status.COMPLETED).exists():
        from rest_framework.exceptions import ValidationError

        raise ValidationError({"detail": "A sale with completed returns cannot be voided."})

    _require_refund_authority(actor, sale, request)

    # Cash refunds leave the drawer, so remember how much before the rows are
    # marked REFUNDED — the session's ledger records it below, if that shift
    # is still open.
    cash_refunded = sum(
        (
            payment.amount
            for payment in payments.filter(
                method=Payment.Method.CASH, status=Payment.Status.COMPLETED
            )
        ),
        Decimal("0"),
    )
    from modules.payments.services import sync_attempt_outcome

    pending = list(payments.filter(status=Payment.Status.PENDING))
    if pending:
        Payment.objects.filter(pk__in=[payment.pk for payment in pending]).update(
            status=Payment.Status.FAILED, updated_at=timezone.now()
        )
        for payment in pending:
            payment.status = Payment.Status.FAILED
            sync_attempt_outcome(payment)
    payments.filter(status=Payment.Status.COMPLETED).update(
        status=Payment.Status.REFUNDED, updated_at=timezone.now()
    )

    released = restore_sale_stock(
        sale=sale,
        actor=actor,
        request=request,
        reason="sale voided",
        audit_action="stock.restored",
    )

    sale.status = Sale.Status.VOIDED
    sale.voided_at = timezone.now()
    sale.voided_by = actor
    sale.void_reason = reason[:255]
    sale.save(update_fields=["status", "voided_at", "voided_by", "void_reason"])

    record_audit(
        action="sale.voided",
        entity_type="sale",
        entity_id=sale.pk,
        actor=actor,
        request=request,
        before={"status": Sale.Status.COMPLETED},
        after={
            "status": sale.status,
            "reason": sale.void_reason,
            "stock_restored": released,
            "total_amount": str(sale.total_amount),
        },
    )

    _record_session_cash_out(
        sale,
        amount=cash_refunded,
        reason=f"Void of sale {sale.sale_number}",
        reference=sale.sale_number,
        actor=actor,
        request=request,
    )

    # The compliance document must agree with the money: a voided sale must
    # not leave an ISSUED invoice describing money the shop no longer holds.
    # Imported here — the etims module sits below sales in the dependency
    # order, and the import direction rule is worth keeping honest.
    from modules.etims.services import cancel_invoice_for_sale

    cancel_invoice_for_sale(
        sale=sale,
        reason=reason or "Sale voided",
        actor=actor,
        request=request,
    )
    return sale


def record_sale_cash_in(*, sale, amount, actor, request=None) -> None:
    """Record cash entering the drawer against a sale, if the shift is open.

    The mirror of ``_record_session_cash_out`` for money in. Every completed
    cash payment on a sale must land in the drawer's ledger, from whichever
    endpoint it was recorded — a sale created as a cash sale or a cash leg of
    a split settled at the payments endpoint — or the shift reconciles short
    by exactly that leg. A sale with no open session (no till, or the shift
    already closed) records nothing: the cashier enters it manually, the same
    way a late refund is handled.
    """
    if amount is None or amount <= 0:
        return

    from modules.branches.models import CashMovement, CashSession
    from modules.branches.services import record_cash_movement

    session = CashSession.objects.filter(
        pk=sale.cash_session_id, status=CashSession.Status.OPEN
    ).first()
    if session is None:
        return

    record_cash_movement(
        session=session,
        movement_type=CashMovement.Type.CASH_IN,
        source=CashMovement.Source.SALE,
        amount=amount,
        reason=f"Sale {sale.sale_number}",
        reference=sale.sale_number,
        actor=actor,
        request=request,
    )


def _record_session_cash_out(sale, *, amount, reason, reference, actor, request=None) -> None:
    """Record cash leaving the drawer for a refund, on the sale's session.

    Only when that shift is still open: a refund handled after the session
    closed belongs to whatever shift is handling it — that cashier records it
    manually. A closed drawer's totals are never rewritten, so this is a
    no-op rather than an error for a closed session.
    """
    if amount is None or amount <= 0:
        return

    from modules.branches.models import CashMovement, CashSession
    from modules.branches.services import record_cash_movement

    session = CashSession.objects.filter(
        pk=sale.cash_session_id, status=CashSession.Status.OPEN
    ).first()
    if session is None:
        return

    record_cash_movement(
        session=session,
        movement_type=CashMovement.Type.CASH_OUT,
        source=CashMovement.Source.REFUND,
        amount=amount,
        reason=reason,
        reference=reference,
        actor=actor,
        request=request,
    )


@transaction.atomic
def complete_return(*, sale_return, actor, request=None):
    """Authorize the money and the shelf for one return, exactly once."""

    from modules.inventory.models import InventoryMovement, StockAdjustment
    from modules.inventory.services import apply_stock_movement
    from modules.payments.models import Payment

    from .models import Sale, SaleItem, SaleReturn

    sale_return = (
        SaleReturn.objects.select_for_update().select_related("sale").get(pk=sale_return.pk)
    )
    _require_refund_authority(actor, sale_return.sale, request)
    if sale_return.branch_id is not None:
        from modules.branches.models import Branch
        from modules.branches.zreports import ensure_sale_date_not_finalized

        branch = (
            Branch.objects.select_for_update()
            .select_related("organization")
            .get(pk=sale_return.branch_id)
        )
        ensure_sale_date_not_finalized(branch, sale_return.sale)
    if sale_return.status == SaleReturn.Status.COMPLETED:
        return sale_return
    if sale_return.status not in (
        SaleReturn.Status.AUTHORIZED,
        SaleReturn.Status.REQUESTED,
    ):
        from rest_framework.exceptions import ValidationError

        raise ValidationError(
            {"detail": f"Cannot complete a return in status {sale_return.status}."}
        )

    sale = Sale.objects.select_for_update().get(pk=sale_return.sale_id)
    from .settlement import fully_paid_sales

    if not fully_paid_sales(Sale.objects.filter(pk=sale.pk)).exists():
        from rest_framework.exceptions import ValidationError

        raise ValidationError({"detail": "Cannot refund a sale that is not fully paid."})

    if sale_return.refund_amount and sale_return.refund_method == SaleReturn.RefundMethod.MPESA:
        from rest_framework.exceptions import ValidationError

        raise ValidationError(
            {"refund_method": "M-Pesa refunds require a verified provider reversal."}
        )

    lines = list(sale_return.lines.select_related("product", "sale_item"))
    if not lines:
        from rest_framework.exceptions import ValidationError

        raise ValidationError({"detail": "A return needs at least one line."})

    for line in lines:
        item = SaleItem.objects.select_for_update().get(pk=line.sale_item_id)
        if item.quantity_returned + line.quantity > item.quantity:
            from rest_framework.exceptions import ValidationError

            raise ValidationError(
                {
                    "detail": (
                        f"Cannot return more than sold for {item.product.name}. "
                        f"Already returned: {item.quantity_returned}."
                    )
                }
            )
        item.quantity_returned += line.quantity
        item.save(update_fields=["quantity_returned"])

        # A financial refund of a prepared dish does not make the raw
        # ingredients or an unsellable cooked meal available again. The
        # preparation ledger is independent of the sale reservation.
        if item.prepared_meal:
            continue

        # Damaged returns still leave the till; they do not go back to sellable
        # stock. We record the movement with a zero shelf delta by skipping
        # apply when not restocking — but the brief wants a ledger row. A
        # DAMAGE movement of +qty into a non-sellable state is modelled as
        # no BranchStock change: skip apply, write a notes-only movement
        # via apply with allow and then reverse? Simpler: restock applies
        # +qty RETURN; damaged applies +qty then immediately -qty DAMAGE
        # so sellable stock is unchanged and both facts exist.
        if line.restock:
            apply_stock_movement(
                product=line.product,
                quantity=line.quantity,
                movement_type=InventoryMovement.MovementType.RETURN,
                organization=sale.organization,
                branch=sale.branch,
                business_unit=sale.business_unit,
                reference_type="sale_return",
                reference_id=sale_return.pk,
                actor=actor,
                notes=f"Return {sale_return.number} / {sale.sale_number}",
                request=request,
                legacy_adjustment_type=StockAdjustment.AdjustmentType.RETURN,
            )
        else:
            apply_stock_movement(
                product=line.product,
                quantity=line.quantity,
                movement_type=InventoryMovement.MovementType.RETURN,
                organization=sale.organization,
                branch=sale.branch,
                business_unit=sale.business_unit,
                reference_type="sale_return",
                reference_id=sale_return.pk,
                actor=actor,
                notes=f"Return {sale_return.number} (damaged in) / {sale.sale_number}",
                request=request,
                legacy_adjustment_type=StockAdjustment.AdjustmentType.RETURN,
            )
            apply_stock_movement(
                product=line.product,
                quantity=-line.quantity,
                movement_type=InventoryMovement.MovementType.DAMAGE,
                organization=sale.organization,
                branch=sale.branch,
                business_unit=sale.business_unit,
                reference_type="sale_return",
                reference_id=sale_return.pk,
                actor=actor,
                notes=f"Return {sale_return.number} (damaged) / {sale.sale_number}",
                request=request,
                legacy_adjustment_type=StockAdjustment.AdjustmentType.DAMAGE,
            )

    if (
        sale_return.refund_amount
        and sale_return.refund_method != SaleReturn.RefundMethod.STORE_CREDIT
    ):
        method = (
            Payment.Method.MPESA
            if sale_return.refund_method == SaleReturn.RefundMethod.MPESA
            else Payment.Method.CASH
        )
        Payment.objects.create(
            sale=sale,
            method=method,
            amount=sale_return.refund_amount,
            status=Payment.Status.REFUNDED,
            received_by=actor,
            provider_reference=f"refund:{sale_return.number}",
        )

        # A cash refund hands money back through the drawer, so the session's
        # ledger records it like any other outflow. M-Pesa refunds go back
        # through the provider and never touch the drawer.
        if method == Payment.Method.CASH:
            _record_session_cash_out(
                sale,
                amount=sale_return.refund_amount,
                reason=f"Return {sale_return.number}",
                reference=sale_return.number,
                actor=actor,
                request=request,
            )

    now = timezone.now()
    sale_return.status = SaleReturn.Status.COMPLETED
    sale_return.completed_by = actor
    sale_return.completed_at = now
    if sale_return.authorized_by_id is None:
        sale_return.authorized_by = actor
        sale_return.authorized_at = now
    sale_return.save(
        update_fields=[
            "status",
            "completed_by",
            "completed_at",
            "authorized_by",
            "authorized_at",
        ]
    )
    record_audit(
        action="refund.completed",
        entity_type="sale_return",
        entity_id=sale_return.pk,
        actor=actor,
        request=request,
        branch=sale.branch,
        after={
            "sale": sale.sale_number,
            "return": sale_return.number,
            "amount": str(sale_return.refund_amount),
            "reason": sale_return.reason,
            "method": sale_return.refund_method,
        },
    )
    return sale_return
