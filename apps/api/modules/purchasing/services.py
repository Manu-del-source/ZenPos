"""The cost basis: what the catalogue cost column says after a receipt.

Sale lines snapshot ``Product.cost_price`` at sale time, and the P&L's cost
of goods sold sums those snapshots. Until the cost column reflects what was
actually paid for the latest units, both describe the cost the shop *thinks*
it has, not the cost it *has*. When a goods received note posts, the cost
column moves to the weighted average of the stock on hand and the receipt.

History is untouched by design: the GRN lines keep the real receipt costs,
the ledger keeps per-movement costs, and only *future* sale snapshots see the
new basis.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from modules.catalog.models import Product
from modules.core.audit import record_audit, snapshot
from modules.inventory.models import InventoryMovement
from modules.inventory.services import apply_stock_movement
from modules.organizations.models import Organization

from .models import GoodsReceivedNote, PurchaseOrder, PurchaseOrderLine

TWO_PLACES = Decimal("0.01")


def next_grn_number(organization) -> str:
    """Allocate a GRN number under the tenant lock, before row insertion."""
    Organization.objects.select_for_update().get(pk=organization.pk)
    numbers = GoodsReceivedNote.all_objects.filter(organization=organization).values_list(
        "number", flat=True
    )
    highest = max(
        (
            int(number[4:])
            for number in numbers
            if number.startswith("GRN-") and number[4:].isdigit()
        ),
        default=0,
    )
    return f"GRN-{highest + 1:06d}"


def receipt_cost(
    *, on_hand: Decimal, old_cost: Decimal, received_quantity: Decimal, unit_cost: Decimal
) -> Decimal:
    """The weighted-average cost after receiving ``received_quantity`` at ``unit_cost``.

    With nothing on hand the receipt defines the basis outright; averaging
    a stale cost column against zero stock would be inventing a blend.
    """
    if on_hand <= 0:
        return unit_cost.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    total_cost = on_hand * old_cost + received_quantity * unit_cost
    return (total_cost / (on_hand + received_quantity)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def update_product_cost_from_receipt(
    *,
    product,
    on_hand: Decimal,
    received_quantity: Decimal,
    unit_cost: Decimal,
    grn,
    order,
    actor=None,
    request=None,
) -> Decimal:
    """Move the catalogue cost column to the post-receipt weighted average.

    Called inside the GRN post transaction, with the product row already
    locked by the caller — no other receipt can interleave for this product.
    ``on_hand`` is the stock *before* this receipt.

    Two no-ops are deliberate: a zero-cost receipt (a donation, a free
    sample) moves stock but defines no price to average, and a receipt at
    exactly the current cost would otherwise churn the column and the audit
    log about nothing.

    Returns the cost in force afterwards (which may be the previous one).
    """
    if unit_cost is None or unit_cost <= 0:
        return product.cost_price

    new_cost = receipt_cost(
        on_hand=on_hand,
        old_cost=product.cost_price,
        received_quantity=received_quantity,
        unit_cost=unit_cost,
    )
    if new_cost == product.cost_price:
        return new_cost

    old_cost = product.cost_price
    product.cost_price = new_cost
    product.save(update_fields=["cost_price", "updated_at"])
    record_audit(
        action="product.cost_updated",
        entity_type="product",
        entity_id=product.pk,
        actor=actor,
        request=request,
        before={"cost_price": str(old_cost)},
        after={
            "cost_price": str(new_cost),
            "reason": (
                f"GRN {grn.number} against {order.number}"
                if order is not None
                else f"GRN {grn.number} (non-PO receipt)"
            ),
        },
    )
    return new_cost


class GRNPostError(Exception):
    """A safe, operator-facing refusal to post a goods received note."""


@transaction.atomic
def post_goods_received_note(*, grn_id, actor, request=None, organization=None, idempotent=False):
    """Post one draft GRN and move stock exactly once.

    This is the shared transaction for the original PO endpoint and intelligent
    scan receiving. The row locks cover the GRN, its PO and all PO lines. A
    repeated *idempotent* scan confirmation returns the already-posted note;
    the original endpoint keeps its historical 400 response for duplicate post.
    """
    # Lock the note only: PostgreSQL rejects FOR UPDATE on the nullable PO or
    # supplier outer joins. The PO, lines and products are locked separately below.
    queryset = (
        GoodsReceivedNote.objects.select_for_update(of=("self",))
        .select_related("purchase_order", "branch", "organization", "supplier")
        .prefetch_related("lines__product", "lines__purchase_order_line")
    )
    if organization is not None:
        queryset = queryset.filter(organization=organization)
    grn = queryset.get(pk=grn_id)
    if grn.status == GoodsReceivedNote.Status.POSTED:
        if idempotent:
            return grn, False
        raise GRNPostError("This goods received note has already been posted.")
    if not grn.can_transition_to(GoodsReceivedNote.Status.POSTED):
        raise GRNPostError(f"Cannot post a GRN in status {grn.status}.")

    order = None
    if grn.purchase_order_id:
        order = PurchaseOrder.objects.select_for_update().get(pk=grn.purchase_order_id)
        receivable = {PurchaseOrder.Status.APPROVED, PurchaseOrder.Status.PARTIALLY_RECEIVED}
        if order.status not in receivable:
            raise GRNPostError(f"Cannot receive against a purchase order in status {order.status}.")

    lines = list(grn.lines.all())
    if not lines:
        raise GRNPostError("A goods received note needs at least one line to post.")
    po_line_ids = sorted(
        {line.purchase_order_line_id for line in lines if line.purchase_order_line_id}
    )
    locked_lines = {
        row.pk: row
        for row in PurchaseOrderLine.objects.select_for_update()
        .select_related("product")
        .filter(pk__in=po_line_ids)
    }

    for line in lines:
        # quantity_received is the accepted base-unit quantity. Damaged and
        # rejected amounts are recorded on the line but never added to stock.
        accepted = Decimal(line.quantity_received)
        if accepted <= 0:
            raise GRNPostError("Every receipt line needs a positive accepted quantity.")
        po_line = None
        if line.purchase_order_line_id:
            po_line = locked_lines.get(line.purchase_order_line_id)
            if po_line is None:
                raise GRNPostError("A receipt line no longer belongs to this purchase order.")
            outstanding = po_line.quantity - po_line.quantity_received
            if accepted > outstanding:
                raise GRNPostError(
                    f"Cannot receive more than outstanding for {po_line.product.name}. "
                    f"Outstanding: {outstanding}."
                )
            po_line.quantity_received += accepted
            po_line.save(update_fields=["quantity_received", "updated_at"])

        product = Product.objects.select_for_update().get(pk=line.product_id)
        on_hand = Decimal(product.stock_level)
        reference = f"GRN {grn.number}" + (f" / {order.number}" if order else " / non-PO")
        apply_stock_movement(
            product=product,
            quantity=accepted,
            movement_type=InventoryMovement.MovementType.PURCHASE_RECEIPT,
            organization=grn.organization,
            branch=grn.branch,
            reference_type="grn",
            reference_id=grn.pk,
            actor=actor,
            unit_cost=line.unit_cost,
            notes=reference,
            request=request,
        )
        update_product_cost_from_receipt(
            product=product,
            on_hand=on_hand,
            received_quantity=accepted,
            unit_cost=line.unit_cost,
            grn=grn,
            order=order,
            actor=actor,
            request=request,
        )
        damaged = Decimal(getattr(line, "quantity_damaged", 0) or 0)
        rejected = Decimal(getattr(line, "quantity_rejected", 0) or 0)
        if damaged or rejected:
            record_audit(
                action="grn.discrepancy_recorded",
                entity_type="goods_received_line",
                entity_id=line.pk,
                actor=actor,
                request=request,
                branch=grn.branch,
                after={
                    "grn": str(grn.pk),
                    "product": str(product.pk),
                    "damaged": str(damaged),
                    "rejected": str(rejected),
                    "stock_effect": "excluded_from_accepted_quantity",
                },
            )

    if order is not None:
        # Drive the PO lifecycle from live received totals, not this note alone.
        all_lines = list(order.lines.all())
        all_received = all(row.quantity_received >= row.quantity for row in all_lines)
        order.status = (
            PurchaseOrder.Status.RECEIVED
            if all_received
            else PurchaseOrder.Status.PARTIALLY_RECEIVED
        )
        order.save(update_fields=["status", "updated_at"])

    before = snapshot(grn)
    grn.status = GoodsReceivedNote.Status.POSTED
    grn.posted_by = actor if getattr(actor, "is_authenticated", False) else None
    grn.posted_at = timezone.now()
    grn.save(update_fields=["status", "posted_by", "posted_at", "updated_at"])
    record_audit(
        action="grn.posted",
        entity_type="goods_received_note",
        entity_id=grn.pk,
        actor=actor,
        request=request,
        branch=grn.branch,
        before=before,
        after={
            **snapshot(grn),
            "purchase_order_status": order.status if order else None,
            "line_count": len(lines),
        },
    )
    return grn, True
