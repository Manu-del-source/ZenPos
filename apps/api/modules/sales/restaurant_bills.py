"""Split-bill arithmetic and status for restaurant orders.

A split bill is a priced share of one served order, carved from the order's
active lines by whole item quantities (so every unit on the bill is a real
unit on the order and stock moves exactly once per sale line). The shares of
a line's money and tax are computed in whole cents with the leftover pennies
assigned largest-remainder first, so the bills sum back to the order total to
the cent.

Splitting by *amount* is the other half of the same requirement: guests who
each pay a figure rather than a set of dishes settle through split-tender
legs on the bill's sale (``payment_method=SPLIT``), where each cash leg takes
an explicit amount and an M-Pesa leg takes the whole-shilling remainder.
"""

from decimal import Decimal

from rest_framework.exceptions import ValidationError

from .models import RestaurantBill, RestaurantBillItem, Sale
from .restaurant import active_order_items, allocate_total

# Refund/tender settlement states a bill (or plain order sale) can be in.
UNBILLED = "UNBILLED"


def sale_settlement_status(sale):
    """The billing status word for one linked sale, with its pending payment."""
    from modules.payments.models import Payment

    payments = list(sale.payments.all())
    paid = sum(
        (payment.amount for payment in payments if payment.status == Payment.Status.COMPLETED),
        Decimal("0.00"),
    )
    pending = next(
        (payment for payment in payments if payment.status == Payment.Status.PENDING), None
    )
    if sale.status == Sale.Status.VOIDED:
        return "VOIDED", None
    if paid >= sale.total_amount:
        return "PAID", None
    if pending is not None:
        return "PENDING", pending
    if paid:
        return "PARTIAL", None
    if any(payment.status == Payment.Status.FAILED for payment in payments):
        return "FAILED", None
    return "UNPAID", None


def bill_settlement_status(bill):
    if bill.sale_id is None:
        return UNBILLED, None
    return sale_settlement_status(bill.sale)


def order_split_billing(order):
    """Status summary for an order that has been split into bills.

    Returns ``None`` when the order has no bills, so callers keep the
    single-bill path untouched.
    """
    bills = list(order.bills.all())
    if not bills:
        return None
    statuses = []
    for bill in bills:
        status, _pending = bill_settlement_status(bill)
        statuses.append(status)
    if all(status == "PAID" for status in statuses):
        overall = "PAID"
    elif all(status == UNBILLED for status in statuses):
        overall = UNBILLED
    elif any(status == "PENDING" for status in statuses):
        overall = "PENDING"
    elif any(status == "FAILED" for status in statuses):
        overall = "FAILED"
    elif all(status == "VOIDED" for status in statuses):
        overall = "VOIDED"
    else:
        overall = "PARTIAL"
    return {"status": overall, "split": True, "bills": bills}


def _allocate_line_shares(order_items, allocations_by_item):
    """Cents-exact split of each line's subtotal, tax and total across bills.

    ``allocations_by_item`` maps order item id -> list of (bill_index, quantity).
    Returns {(bill_index, item_id): (subtotal, tax, amount)}.
    """
    shares = {}
    for item in order_items:
        entries = allocations_by_item.get(item.id, [])
        if not entries:
            continue
        weights = [quantity for _index, quantity in entries]
        subtotals = allocate_total(item.subtotal, weights)
        taxes = allocate_total(item.tax_amount, weights)
        for (index, _quantity), subtotal, tax in zip(entries, subtotals, taxes, strict=True):
            shares[(index, item.id)] = (subtotal, tax, subtotal + tax)
    return shares


def build_split_bills(order, *, mode, bills=None, count=None, actor=None):
    """Validate and create the bills for a served order. Caller holds the lock.

    ``mode`` is ``ITEMS`` (explicit per-bill line quantities and optional guest
    names) or ``EVEN`` (each active line's quantity spread round-robin over
    ``count`` bills). Every active line quantity must be fully allocated so
    the bills always sum to the order total; the caller checks that nothing is
    billed yet.
    """
    if order.sale_id is not None or order.bills.exists():
        raise ValidationError({"detail": "This order already has a bill or split bills."})
    lines = list(active_order_items(order).order_by("id"))
    if not lines:
        raise ValidationError({"detail": "There are no active items to split."})
    by_id = {line.id: line for line in lines}

    if mode == "ITEMS":
        if not bills:
            raise ValidationError({"bills": "Add at least one bill to split this order."})
        proposed = []
        for spec in bills:
            name = (spec.get("customer_name") or "").strip()[:80]
            rows = {}
            for row in spec["lines"]:
                item_id = row["item"]
                if item_id not in by_id:
                    raise ValidationError(
                        {"bills": "Every split line must belong to an active order item."}
                    )
                quantity = row["quantity"]
                if quantity < 1:
                    raise ValidationError({"bills": "Split quantities must be positive."})
                rows[item_id] = rows.get(item_id, 0) + quantity
            if not rows:
                raise ValidationError({"bills": "A bill needs at least one item."})
            proposed.append({"customer_name": name, "rows": rows})
    elif mode == "EVEN":
        if count is None or count < 2 or count > 20:
            raise ValidationError({"count": "Split evenly into between 2 and 20 bills."})
        proposed = [{"customer_name": "", "rows": {}} for _ in range(count)]
        for line in lines:
            base, extra = divmod(line.quantity, count)
            # A line of 1 cannot be spread over 2 bills: assignment by whole
            # units is refused rather than inventing fractional stock units.
            for index in range(count):
                quantity = base + (1 if index < extra else 0)
                if quantity:
                    proposed[index]["rows"][line.id] = quantity
    else:
        raise ValidationError({"mode": "Choose ITEMS or EVEN."})

    for position, spec in enumerate(proposed):
        if not spec["rows"]:
            raise ValidationError(
                {
                    "bills": (
                        f"Bill {position + 1} would be empty: there are fewer whole items "
                        "than bills. Assign items to bills or use split payments by amount."
                    )
                }
            )

    # Every active unit must be allocated exactly once — no orphans and no
    # double-billing, so the bill amounts reconcile to the order total.
    allocated = {line.id: 0 for line in lines}
    for spec in proposed:
        for item_id, quantity in spec["rows"].items():
            allocated[item_id] += quantity
    for line in lines:
        if allocated[line.id] != line.quantity:
            raise ValidationError(
                {
                    "bills": (
                        f"Allocate all {line.quantity} × {line.product.name} across the "
                        "bills; the split must add up to the order."
                    )
                }
            )

    allocations_by_item = {}
    for bill_index, spec in enumerate(proposed):
        for item_id, quantity in spec["rows"].items():
            allocations_by_item.setdefault(item_id, []).append((bill_index, quantity))
    shares = _allocate_line_shares(lines, allocations_by_item)

    created = []
    for bill_index, spec in enumerate(proposed):
        subtotal = Decimal("0.00")
        tax = Decimal("0.00")
        rows = []
        for item_id, quantity in sorted(spec["rows"].items()):
            line_subtotal, line_tax, line_amount = shares[(bill_index, item_id)]
            subtotal += line_subtotal
            tax += line_tax
            rows.append((item_id, quantity, line_subtotal, line_tax, line_amount))
        if subtotal + tax <= 0:
            raise ValidationError({"bills": "A bill must have a positive amount."})
        bill = RestaurantBill.objects.create(
            order=order,
            position=bill_index + 1,
            customer_name=spec["customer_name"],
            subtotal=subtotal,
            tax_amount=tax,
            amount=subtotal + tax,
            created_by=actor,
        )
        RestaurantBillItem.objects.bulk_create(
            [
                RestaurantBillItem(
                    bill=bill,
                    order_item_id=item_id,
                    quantity=quantity,
                    subtotal=line_subtotal,
                    tax_amount=line_tax,
                    amount=line_amount,
                )
                for item_id, quantity, line_subtotal, line_tax, line_amount in rows
            ]
        )
        created.append(bill)
    return created
