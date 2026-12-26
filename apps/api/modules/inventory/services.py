"""The single writer of stock.

Every change to on-hand quantity goes through ``apply_stock_movement``. The
movement row is the explanation; ``BranchStock`` is the current balance at a
branch; ``Product.stock_level`` is kept in step so the existing POS path still
reads a number it understands.

Callers must already be inside ``transaction.atomic()``. This function locks
the product (and the branch balance when a branch is named) so two cashiers
cannot both sell the last unit.
"""

import hashlib
import json
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from modules.catalog.models import Product
from modules.core.audit import record_audit
from modules.organizations.models import Organization

from .models import (
    BranchStock,
    InventoryMovement,
    KitchenStock,
    StockAdjustment,
    StockCount,
    StockCountLine,
)

ADJUSTMENT_TO_MOVEMENT = {
    StockAdjustment.AdjustmentType.RESTOCK: InventoryMovement.MovementType.PURCHASE_RECEIPT,
    StockAdjustment.AdjustmentType.DAMAGE: InventoryMovement.MovementType.DAMAGE,
    StockAdjustment.AdjustmentType.RETURN: InventoryMovement.MovementType.RETURN,
    StockAdjustment.AdjustmentType.ADJUST: InventoryMovement.MovementType.ADJUSTMENT,
    StockAdjustment.AdjustmentType.EXPIRE: InventoryMovement.MovementType.OTHER,
}

# Reference type every opening-balance movement carries. It is what makes an
# opening stock request replayable: the product, branch and client reference
# identify the movement, so a retry finds it instead of posting more stock.
OPENING_STOCK_REFERENCE_TYPE = "opening_stock"

ADD_STOCK_GUIDANCE = (
    "Add stock later with Goods Receiving (a purchase receipt) or an authorised stock adjustment."
)


def _as_decimal(value) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


@transaction.atomic
def apply_stock_movement(
    *,
    product,
    quantity,
    movement_type,
    organization=None,
    branch=None,
    business_unit=None,
    reference_type: str = "",
    reference_id: str = "",
    actor=None,
    unit_cost=None,
    notes: str = "",
    allow_negative: bool = False,
    legacy_adjustment_type=None,
    request=None,
) -> InventoryMovement:
    """Apply a signed quantity change and write the ledger row.

    ``quantity`` is the delta: positive adds stock, negative removes it.
    ``allow_negative`` is for corrections that must be able to drive a balance
    below zero; sales, receipts and transfers leave it false.
    """
    quantity = _as_decimal(quantity)
    if quantity == 0:
        raise ValidationError({"quantity": "Quantity change cannot be zero."})

    product = Product.objects.select_for_update().get(pk=product.pk)
    organization = organization or product.organization

    if business_unit is not None:
        if business_unit.organization_id != organization.pk:
            raise ValidationError(
                {"business_unit": "The department belongs to another organization."}
            )
        if branch is None or business_unit.branch_id != branch.pk:
            raise ValidationError(
                {"business_unit": "The department must belong to the selected branch."}
            )

    if branch is not None:
        # Seed the first branch balance from the catalogue column so stock
        # that predates per-branch inventory remains sellable. Later branches
        # start at zero and must be filled by receiving or transfer.
        initial = Decimal("0")
        if not BranchStock.objects.filter(product=product).exists():
            initial = Decimal(product.stock_level)
        stock, _created = BranchStock.objects.get_or_create(
            organization=organization,
            branch=branch,
            product=product,
            defaults={"quantity": initial},
        )
        stock = BranchStock.objects.select_for_update().get(pk=stock.pk)
        before = stock.quantity
        after = before + quantity
        if after < 0 and not allow_negative:
            raise ValidationError(
                f"Insufficient stock for {product.name} at {branch.name}. Available: {before}."
            )
        if quantity < 0:
            # Product and branch locks also serialize internal transfers.
            kitchens = list(stock.kitchens.select_for_update())
            kitchen = next(
                (k for k in kitchens if k.department_id == getattr(business_unit, "pk", None)), None
            )
            if kitchen and movement_type == InventoryMovement.MovementType.RESTAURANT_USE:
                if kitchen.quantity < -quantity:
                    raise ValidationError(
                        {"ingredients": f"Transfer more {product.name} to the kitchen."}
                    )
                kitchen.quantity += quantity
                kitchen.save(update_fields=["quantity"])
            elif kitchens and after < sum(k.quantity for k in kitchens):
                raise ValidationError({"quantity": f"{product.name} is allocated to a kitchen."})
        # Preserve any legacy, unallocated catalogue balance, but do not
        # repeatedly truncate fractional movements. The ledger is authoritative;
        # only the integer portion of the aggregate delta reaches stock_level.
        legacy_delta = int(quantity)
        if quantity != quantity.to_integral_value():
            total = BranchStock.objects.filter(product=product).aggregate(total=Sum("quantity"))[
                "total"
            ]
            legacy_delta = int(total + quantity) - int(total)
        stock.quantity = after
        stock.save(update_fields=["quantity", "updated_at"])
    else:
        before = Decimal(product.stock_level)
        after = before + quantity
        if (
            quantity < 0
            and KitchenStock.objects.filter(stock__product=product, quantity__gt=0).exists()
        ):
            raise ValidationError(
                {"quantity": "Use a branch stock count for products allocated to kitchens."}
            )
        if after < 0 and not allow_negative:
            raise ValidationError(f"Insufficient stock for {product.name}. Available: {before}.")

    # Catalogue column is a compatibility integer. Branch balances retain
    # exact decimal quantities, including ingredients and weighed stock.
    if branch is not None:
        product.stock_level += legacy_delta
    else:
        product.stock_level = int(Decimal(product.stock_level) + quantity)
    product.save(update_fields=["stock_level", "updated_at"])

    movement = InventoryMovement.objects.create(
        organization=organization,
        branch=branch,
        business_unit=business_unit,
        product=product,
        quantity=quantity,
        movement_type=movement_type,
        reference_type=reference_type or "",
        reference_id=str(reference_id) if reference_id else "",
        actor=actor,
        quantity_before=before,
        quantity_after=after,
        unit_cost=unit_cost,
        notes=notes or "",
    )

    if legacy_adjustment_type is not None:
        StockAdjustment.objects.create(
            product=product,
            user=actor,
            quantity=int(quantity),
            type=legacy_adjustment_type,
            notes=notes or "",
        )

    record_audit(
        action="inventory.moved",
        entity_type="inventory_movement",
        entity_id=movement.pk,
        actor=actor,
        request=request,
        branch=branch,
        after={
            "product": str(product.pk),
            "movement_type": movement_type,
            "quantity": str(quantity),
            "quantity_before": str(before),
            "quantity_after": str(after),
            "reference_type": reference_type or "",
            "reference_id": str(reference_id) if reference_id else "",
        },
    )
    return movement


def _opening_stock_already_recorded(product, branch) -> ValidationError:
    return ValidationError(
        {
            "opening_stock": (
                f"Opening stock for {product.name} at {branch.name} has already been "
                f"recorded. {ADD_STOCK_GUIDANCE}"
            )
        }
    )


@transaction.atomic
def initialize_opening_stock(
    *,
    product,
    branch,
    quantity,
    actor=None,
    reason: str = "",
    reference_id: str = "",
    request=None,
):
    """Record the first stock of a product at one branch.

    Returns ``(movement, created)``. ``created`` is ``False`` when the same
    request is retried with the same client reference: the movement it already
    wrote is returned unchanged, so no stock is added twice.

    Opening stock is deliberately narrower than an adjustment. It is only for
    a product that has no stock history yet, at a branch the caller may work
    in, and it always writes an ``OPENING_BALANCE`` ledger row carrying the
    employee, branch, quantity, timestamp and reason. Every later increase is
    a Goods Receiving receipt or an authorised adjustment, which keeps the
    first balance distinguishable from ordinary replenishment.
    """
    product = Product.objects.select_for_update().get(pk=product.pk)
    organization = product.organization

    if branch is None:
        raise ValidationError({"branch": "Opening stock must be recorded at a specific branch."})
    if branch.organization_id != organization.pk:
        raise ValidationError({"branch": "That branch belongs to another organization."})

    quantity = _as_decimal(quantity)
    if quantity <= 0:
        raise ValidationError({"quantity": "Opening stock must be greater than zero."})

    if not product.track_inventory:
        raise ValidationError(
            {
                "opening_stock": (
                    "Turn on stock tracking for this product before recording opening stock."
                )
            }
        )

    reference_id = str(reference_id or "").strip()[:64]

    if reference_id:
        replay = (
            InventoryMovement.objects.filter(
                organization=organization,
                reference_type=OPENING_STOCK_REFERENCE_TYPE,
                reference_id=reference_id,
            )
            .select_related("product", "branch")
            .first()
        )
        if replay is not None:
            if replay.product_id != product.pk or replay.branch_id != branch.pk:
                raise ValidationError(
                    {
                        "reference": (
                            "This opening stock reference was already used to record "
                            "stock for another product or branch."
                        )
                    }
                )
            return replay, False

    already_open = InventoryMovement.objects.filter(
        organization=organization,
        product=product,
        branch=branch,
        movement_type=InventoryMovement.MovementType.OPENING_BALANCE,
    ).first()
    if already_open is not None:
        raise _opening_stock_already_recorded(product, branch)

    # A product whose stock has already started moving is not being opened; it
    # is being replenished, and that must be recorded as a receipt or an
    # adjustment so the history says what actually happened. A second branch
    # may still open its own balance: one catalogue product can be introduced
    # to several shops, and each branch's first balance is a separate fact.
    has_opening_balance = InventoryMovement.objects.filter(
        product=product, movement_type=InventoryMovement.MovementType.OPENING_BALANCE
    ).exists()
    moved_otherwise = (
        InventoryMovement.objects.filter(product=product)
        .exclude(movement_type=InventoryMovement.MovementType.OPENING_BALANCE)
        .exists()
    )
    if (
        BranchStock.objects.filter(product=product, branch=branch).exists()
        or moved_otherwise
        or (not has_opening_balance and Decimal(product.stock_level) != 0)
    ):
        raise ValidationError(
            {
                "opening_stock": (
                    f"{product.name} already has a stock balance or stock history at "
                    f"{branch.name}, so opening stock cannot be set. " + ADD_STOCK_GUIDANCE
                )
            }
        )

    try:
        with transaction.atomic():
            movement = apply_stock_movement(
                product=product,
                quantity=quantity,
                movement_type=InventoryMovement.MovementType.OPENING_BALANCE,
                organization=organization,
                branch=branch,
                reference_type=OPENING_STOCK_REFERENCE_TYPE,
                reference_id=reference_id,
                actor=actor,
                notes=(reason or "").strip() or "Opening stock",
                request=request,
            )
    except IntegrityError:
        # Lost a race against an identical retry: the unique constraint on the
        # opening-balance reference is the arbiter, and the row it protected
        # is the answer both callers need.
        replay = (
            InventoryMovement.objects.filter(
                organization=organization,
                reference_type=OPENING_STOCK_REFERENCE_TYPE,
                reference_id=reference_id,
            )
            .select_related("product", "branch")
            .first()
        )
        if replay is not None and reference_id:
            return replay, False
        raise

    record_audit(
        action="inventory.opening_stock",
        entity_type="inventory_movement",
        entity_id=movement.pk,
        actor=actor,
        request=request,
        branch=branch,
        after={
            "product": str(product.pk),
            "branch": str(branch.pk),
            "quantity": str(quantity),
            "quantity_after": str(movement.quantity_after),
            "reason": (reason or "").strip() or "Opening stock",
            "reference": reference_id,
        },
    )
    return movement, True


def _next_count_number(organization) -> str:
    last = (
        StockCount.objects.filter(organization=organization)
        .order_by("-number")
        .values_list("number", flat=True)
        .first()
    )
    if last is None or not last.startswith("SC-"):
        return "SC-000001"
    return f"SC-{int(last[3:]) + 1:06d}"


def post_stock_count(
    *,
    organization,
    branch,
    counts,
    actor=None,
    request=None,
    notes: str = "",
    client_key=None,
) -> StockCount:
    """Post one physical count, optionally idempotent on ``client_key``.

    Rows may be legacy ``(product, counted_quantity)`` pairs or scanner rows
    ``(product, counted_quantity, variance_reason)``. New keyed workflows must
    explain every non-zero variance; legacy unkeyed submissions remain valid.
    The organization lock serializes retry lookup and number allocation, then
    products are locked in primary-key order before any stock movement.
    """
    normalized = []
    for row in counts:
        product, counted = row[:2]
        reason = str(row[2]).strip() if len(row) > 2 and row[2] is not None else ""
        normalized.append((product, _as_decimal(counted), reason))
    pairs = sorted(normalized, key=lambda row: row[0].pk)
    for _product, counted, _reason in pairs:
        if counted < 0:
            raise ValidationError({"counts": "A counted quantity cannot be negative."})
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "branch": str(branch.pk),
                "notes": notes or "",
                "counts": [
                    [str(product.pk), str(counted), reason]
                    for product, counted, reason in pairs
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()

    with transaction.atomic():
        organization = Organization.objects.select_for_update().get(pk=organization.pk)
        if client_key is not None:
            existing = StockCount.objects.filter(
                organization=organization, client_key=client_key
            ).first()
            if existing is not None:
                if existing.payload_hash != fingerprint:
                    raise ValidationError(
                        {"client_key": "This count key was already used for different data."}
                    )
                return existing

        count = StockCount.objects.create(
            organization=organization,
            branch=branch,
            number=_next_count_number(organization),
            counted_at=timezone.now(),
            counted_by=actor if getattr(actor, "is_authenticated", False) else None,
            notes=notes or "",
            client_key=client_key,
            payload_hash=fingerprint if client_key is not None else "",
        )
        corrected = 0
        for product, counted, reason in pairs:
            product = Product.objects.select_for_update().get(pk=product.pk)
            book = branch_on_hand(product, branch)
            variance = counted - book
            if variance != 0 and client_key is not None and not reason:
                raise ValidationError(
                    {"counts": f"Explain the variance for {product.name} before posting."}
                )
            if variance != 0:
                apply_stock_movement(
                    product=product,
                    quantity=variance,
                    movement_type=InventoryMovement.MovementType.STOCK_COUNT,
                    organization=organization,
                    branch=branch,
                    reference_type="stock_count",
                    reference_id=count.pk,
                    actor=actor,
                    notes=(
                        f"Stock count {count.number} at {branch.name}: "
                        f"counted {counted}, book {book}"
                        + (f"; reason: {reason}" if reason else "")
                    ),
                    request=request,
                )
                corrected += 1
            StockCountLine.objects.create(
                stock_count=count,
                product=product,
                book_quantity=book,
                counted_quantity=counted,
                variance=variance,
                variance_reason=reason,
            )

        record_audit(
            action="inventory.stock_counted",
            entity_type="stock_count",
            entity_id=count.pk,
            actor=actor,
            request=request,
            branch=branch,
            after={
                "number": count.number,
                "branch": branch.name,
                "lines": len(pairs),
                "corrected": corrected,
                "idempotent": client_key is not None,
            },
        )
    return count


def branch_on_hand(product, branch) -> Decimal:
    """Current branch balance, or zero when the product has never moved there."""
    if branch is None:
        return Decimal(product.stock_level)
    row = BranchStock.objects.filter(branch=branch, product=product).first()
    return row.quantity if row is not None else Decimal("0")


def available_for_sale(product, branch=None) -> Decimal:
    """Units the till may sell.

    Prefer the branch balance when one exists for this product at this branch.
    Otherwise fall back to the catalogue column so stock that predates
    per-branch inventory is still sellable at the first till that asks.
    """
    if not product.track_inventory:
        return Decimal("Infinity")
    if branch is not None:
        row = BranchStock.objects.filter(branch=branch, product=product).first()
        if row is not None:
            reserved = row.kitchens.aggregate(total=Sum("quantity"))["total"] or Decimal("0")
            return row.quantity - reserved
        if BranchStock.objects.filter(product=product).exists():
            return Decimal("0")
    return Decimal(product.stock_level)
