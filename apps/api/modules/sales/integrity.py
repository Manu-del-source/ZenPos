"""Read-only integrity checks for restaurant split bills and settlement links."""

from collections import Counter, defaultdict
from decimal import Decimal

from django.db.models import OuterRef, Prefetch, Subquery

from modules.core.integrity import IntegrityReport, IntegrityScope
from modules.payments.models import Payment

from .models import (
    RestaurantBill,
    RestaurantBillItem,
    RestaurantOrder,
    RestaurantOrderItem,
    Sale,
)
from .restaurant import allocate_total

ZERO_MONEY = Decimal("0.00")


def scoped_restaurant_orders(scope: IntegrityScope):
    queryset = RestaurantOrder.objects.all()
    if scope.organization_id is not None:
        queryset = queryset.filter(organization_id=scope.organization_id)
    if scope.branch_id is not None:
        queryset = queryset.filter(branch_id=scope.branch_id)
    if scope.created_from is not None:
        queryset = queryset.filter(created_at__gte=scope.created_from)
    if scope.created_before is not None:
        queryset = queryset.filter(created_at__lt=scope.created_before)
    return queryset


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _order_queryset(scope: IntegrityScope):
    bill_lines = Prefetch(
        "lines",
        queryset=RestaurantBillItem.objects.select_related("order_item__product").order_by(
            "order_item_id", "pk"
        ),
        to_attr="integrity_lines",
    )
    sale_order_link = RestaurantOrder.objects.filter(sale_id=OuterRef("sale_id")).values("pk")[:1]
    bills = Prefetch(
        "bills",
        queryset=RestaurantBill.objects.select_related("sale")
        .annotate(sale_parent_order_id=Subquery(sale_order_link))
        .prefetch_related(
            bill_lines,
            "sale__payments",
            "sale__items",
        )
        .order_by("position", "pk"),
        to_attr="integrity_bills",
    )
    items = Prefetch(
        "items",
        queryset=RestaurantOrderItem.objects.select_related("product").order_by("pk"),
        to_attr="integrity_items",
    )
    return scoped_restaurant_orders(scope).select_related(
        "sale",
        "branch",
        "business_unit",
        "table",
    ).prefetch_related(
        items,
        bills,
        "sale__payments",
        "sale__items",
    ).order_by("pk")


def _check_order_totals(report: IntegrityReport, order, active_items) -> tuple[Decimal, Decimal]:
    subtotal = sum((item.subtotal for item in active_items), ZERO_MONEY)
    tax = sum((item.tax_amount for item in active_items), ZERO_MONEY)
    total = subtotal + tax
    if order.subtotal_amount != subtotal:
        report.add_issue(
            "ERROR",
            "restaurant_order_subtotal_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message=(
                "The order subtotal differs from its active order items "
                f"(recorded={_money(order.subtotal_amount)}, items={_money(subtotal)})."
            ),
        )
    if order.tax_amount != tax:
        report.add_issue(
            "ERROR",
            "restaurant_order_tax_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message=(
                "The order tax differs from its active order items "
                f"(recorded={_money(order.tax_amount)}, items={_money(tax)})."
            ),
        )
    if order.total_amount != total:
        report.add_issue(
            "ERROR",
            "restaurant_order_total_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message=(
                "The order total differs from its active item subtotal and tax "
                f"(recorded={_money(order.total_amount)}, items={_money(total)})."
            ),
        )
    return subtotal, tax


def _check_bill_sale(report: IntegrityReport, order, bill) -> None:
    sale = bill.sale
    if sale.organization_id != order.organization_id or sale.branch_id != order.branch_id:
        report.add_issue(
            "ERROR",
            "split_bill_sale_scope_mismatch",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message="The bill's sale does not match the restaurant order organization and branch.",
        )
    if sale.business_unit_id != order.business_unit_id:
        report.add_issue(
            "ERROR",
            "split_bill_sale_business_unit_mismatch",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message="The bill's sale does not match the restaurant order business unit.",
        )
    if sale.total_amount != bill.amount:
        report.add_issue(
            "ERROR",
            "split_bill_sale_total_mismatch",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message=(
                "The linked sale total differs from the bill amount "
                f"(sale={_money(sale.total_amount)}, bill={_money(bill.amount)})."
            ),
        )
    if sale.tax_amount != bill.tax_amount:
        report.add_issue(
            "ERROR",
            "split_bill_sale_tax_mismatch",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message=(
                "The linked sale tax differs from the bill tax "
                f"(sale={_money(sale.tax_amount)}, bill={_money(bill.tax_amount)})."
            ),
        )

    expected_quantities: dict[int, int] = defaultdict(int)
    for line in bill.integrity_lines:
        if line.order_item.order_id == order.pk:
            expected_quantities[line.order_item.product_id] += line.quantity
    sale_quantities: dict[int, Decimal] = defaultdict(Decimal)
    for item in sale.items.all():
        sale_quantities[item.product_id] += item.quantity
    if dict(expected_quantities) != dict(sale_quantities):
        report.add_issue(
            "ERROR",
            "split_bill_sale_items_mismatch",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message="The linked sale's product quantities do not match the bill allocations.",
        )

    if order.sale_id == sale.pk:
        report.add_issue(
            "ERROR",
            "split_bill_and_order_share_sale",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message="A split bill sale is also linked as the restaurant order's single sale.",
        )
    if bill.sale_parent_order_id is not None and bill.sale_parent_order_id != order.pk:
        report.add_issue(
            "ERROR",
            "split_bill_sale_linked_to_another_order",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message="The bill's sale is also linked to a different restaurant order.",
        )

    payments = list(sale.payments.all())
    paid = sum(
        (payment.amount for payment in payments if payment.status == Payment.Status.COMPLETED),
        ZERO_MONEY,
    )
    pending = [payment for payment in payments if payment.status == Payment.Status.PENDING]
    allocated = paid + sum((payment.amount for payment in pending), ZERO_MONEY)
    if sale.status == Sale.Status.VOIDED and (paid > 0 or pending):
        report.add_issue(
            "ERROR",
            "voided_split_bill_has_live_payment",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message="A voided split-bill sale still has a completed or pending payment.",
        )
    if sale.status != Sale.Status.VOIDED and sale.payment_method == Sale.PaymentMethod.CASH:
        if paid != sale.total_amount or pending:
            report.add_issue(
                "ERROR",
                "cash_split_bill_outstanding",
                record_type="restaurant_bill",
                record_id=bill.pk,
                message=(
                    "A cash split bill is not fully represented by completed cash payments "
                    f"(outstanding={_money(sale.total_amount - paid)})."
                ),
            )
    if (
        sale.status != Sale.Status.VOIDED
        and sale.payment_method == Sale.PaymentMethod.MPESA
        and (paid > 0 or pending)
        and allocated != sale.total_amount
    ):
        report.add_issue(
            "ERROR",
            "mpesa_split_bill_outstanding_allocation",
            record_type="restaurant_bill",
            record_id=bill.pk,
            message=(
                "An M-Pesa split-bill sale with a payment in flight or completed does not have "
                "allocations equal to its total "
                f"(allocated={_money(allocated)}, sale={_money(sale.total_amount)})."
            ),
        )


def _check_split_order(report: IntegrityReport, order) -> None:
    bills = order.integrity_bills
    if not bills:
        return
    report.increment("split_orders")

    if order.branch.organization_id != order.organization_id:
        report.add_issue(
            "ERROR",
            "restaurant_order_branch_scope_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message="The restaurant order branch belongs to another organization.",
        )
    if (
        order.business_unit.organization_id != order.organization_id
        or order.business_unit.branch_id != order.branch_id
    ):
        report.add_issue(
            "ERROR",
            "restaurant_order_business_unit_scope_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message="The restaurant order department does not match its organization and branch.",
        )
    if order.table_id is not None and order.table.business_unit_id != order.business_unit_id:
        report.add_issue(
            "ERROR",
            "restaurant_order_table_scope_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message="The restaurant order table belongs to another department.",
        )

    positions = [bill.position for bill in bills]
    if positions != list(range(1, len(bills) + 1)):
        report.add_issue(
            "ERROR",
            "split_bill_positions_invalid",
            record_type="restaurant_order",
            record_id=order.pk,
            message="Split bill positions are not unique and contiguous from one.",
        )

    items = order.integrity_items
    active_items = [
        item for item in items if item.preparation_status != RestaurantOrder.Status.CANCELLED
    ]
    all_items_by_id = {item.pk: item for item in items}
    active_by_id = {item.pk: item for item in active_items}
    if order.status != RestaurantOrder.Status.SERVED:
        report.add_issue(
            "ERROR",
            "split_order_not_served",
            record_type="restaurant_order",
            record_id=order.pk,
            message="A split-billed order is not in SERVED status.",
        )
    if order.sale_id is not None:
        report.add_issue(
            "ERROR",
            "split_order_has_single_sale",
            record_type="restaurant_order",
            record_id=order.pk,
            message="A split-billed order also has a single-sale link.",
        )
    if not active_items:
        report.add_issue(
            "ERROR",
            "split_order_has_no_active_items",
            record_type="restaurant_order",
            record_id=order.pk,
            message="The split-billed order has no active order items.",
        )
    for item in active_items:
        if item.quantity <= 0 or item.unit_price < 0 or item.subtotal < 0 or item.tax_amount < 0:
            report.add_issue(
                "ERROR",
                "restaurant_order_item_money_or_quantity_invalid",
                record_type="restaurant_order_item",
                record_id=item.pk,
                message="An active order item has an invalid quantity or negative money value.",
            )
        if item.product.organization_id != order.organization_id:
            report.add_issue(
                "ERROR",
                "restaurant_order_item_product_scope_mismatch",
                record_type="restaurant_order_item",
                record_id=item.pk,
                message="The restaurant order item product belongs to another organization.",
            )

    order_subtotal, order_tax = _check_order_totals(report, order, active_items)
    allocated_by_item: dict[int, list[tuple[object, RestaurantBillItem]]] = defaultdict(list)
    bill_subtotal_total = ZERO_MONEY
    bill_tax_total = ZERO_MONEY
    bill_amount_total = ZERO_MONEY

    for bill in bills:
        report.increment("restaurant_bills")
        lines = bill.integrity_lines
        if not lines:
            report.add_issue(
                "ERROR",
                "split_bill_without_items",
                record_type="restaurant_bill",
                record_id=bill.pk,
                message="The split bill has no allocated order items.",
            )
        if bill.amount <= 0:
            report.add_issue(
                "ERROR",
                "split_bill_amount_nonpositive",
                record_type="restaurant_bill",
                record_id=bill.pk,
                message="The split bill amount is not positive.",
            )

        line_subtotal_total = ZERO_MONEY
        line_tax_total = ZERO_MONEY
        line_amount_total = ZERO_MONEY
        allocations_for_bill = Counter()
        for line in lines:
            report.increment("restaurant_bill_items")
            line_subtotal_total += line.subtotal
            line_tax_total += line.tax_amount
            line_amount_total += line.amount
            allocations_for_bill[line.order_item_id] += 1

            if line.quantity <= 0 or line.subtotal < 0 or line.tax_amount < 0 or line.amount < 0:
                report.add_issue(
                    "ERROR",
                    "split_bill_item_amount_or_quantity_invalid",
                    record_type="restaurant_bill_item",
                    record_id=line.pk,
                    message="A bill item has a non-positive quantity or negative money value.",
                )
            if line.amount != line.subtotal + line.tax_amount:
                report.add_issue(
                    "ERROR",
                    "split_bill_item_total_mismatch",
                    record_type="restaurant_bill_item",
                    record_id=line.pk,
                    message=(
                        "The bill item amount does not equal its subtotal plus tax "
                        f"(amount={_money(line.amount)}, "
                        f"expected={_money(line.subtotal + line.tax_amount)})."
                    ),
                )
            if line.order_item.order_id != bill.order_id:
                report.add_issue(
                    "CRITICAL",
                    "cross_order_bill_item_reference",
                    record_type="restaurant_bill_item",
                    record_id=line.pk,
                    message="The bill item references an order item from another order.",
                )
                continue

            if line.order_item_id not in active_by_id:
                if line.order_item_id in all_items_by_id:
                    report.add_issue(
                        "ERROR",
                        "inactive_order_item_allocated",
                        record_type="restaurant_bill_item",
                        record_id=line.pk,
                        message="A cancelled order item is still allocated to a bill.",
                    )
                else:
                    report.add_issue(
                        "ERROR",
                        "bill_item_order_item_missing",
                        record_type="restaurant_bill_item",
                        record_id=line.pk,
                        message="The bill item does not resolve to an active item on its order.",
                    )
            else:
                allocated_by_item[line.order_item_id].append((bill, line))

        for _order_item_id, copies in allocations_for_bill.items():
            if copies > 1:
                report.add_issue(
                    "ERROR",
                    "duplicate_bill_item_allocation",
                    record_type="restaurant_bill",
                    record_id=bill.pk,
                    message=(
                        "The bill contains multiple allocation rows for the same order item "
                        f"({copies} rows)."
                    ),
                )

        if bill.subtotal != line_subtotal_total:
            report.add_issue(
                "ERROR",
                "split_bill_subtotal_mismatch",
                record_type="restaurant_bill",
                record_id=bill.pk,
                message=(
                    "The bill subtotal differs from the sum of its allocation lines "
                    f"(bill={_money(bill.subtotal)}, lines={_money(line_subtotal_total)})."
                ),
            )
        if bill.tax_amount != line_tax_total:
            report.add_issue(
                "ERROR",
                "split_bill_tax_mismatch",
                record_type="restaurant_bill",
                record_id=bill.pk,
                message=(
                    "The bill tax differs from the sum of its allocation-line taxes "
                    f"(bill={_money(bill.tax_amount)}, lines={_money(line_tax_total)})."
                ),
            )
        if bill.amount != line_amount_total or bill.amount != bill.subtotal + bill.tax_amount:
            report.add_issue(
                "ERROR",
                "split_bill_total_mismatch",
                record_type="restaurant_bill",
                record_id=bill.pk,
                message=(
                    "The bill amount does not equal its allocation totals "
                    f"(bill={_money(bill.amount)}, lines={_money(line_amount_total)})."
                ),
            )

        bill_subtotal_total += bill.subtotal
        bill_tax_total += bill.tax_amount
        bill_amount_total += bill.amount
        if bill.sale_id is not None:
            _check_bill_sale(report, order, bill)

    for item in active_items:
        allocations = allocated_by_item.get(item.pk, [])
        quantity = sum(line.quantity for _bill, line in allocations)
        if quantity == 0:
            report.add_issue(
                "ERROR",
                "split_order_item_missing_allocation",
                record_type="restaurant_order_item",
                record_id=item.pk,
                message="An active order item has no bill allocation.",
            )
        elif quantity < item.quantity:
            report.add_issue(
                "ERROR",
                "split_order_item_underallocated",
                record_type="restaurant_order_item",
                record_id=item.pk,
                message=(
                    "An active order item is allocated fewer units than ordered "
                    f"(allocated={quantity}, ordered={item.quantity})."
                ),
            )
        elif quantity > item.quantity:
            report.add_issue(
                "CRITICAL",
                "split_order_item_overallocated",
                record_type="restaurant_order_item",
                record_id=item.pk,
                message=(
                    "An active order item is allocated more units than ordered "
                    f"(allocated={quantity}, ordered={item.quantity})."
                ),
            )

        allocation_bill_ids = [bill.pk for bill, _line in allocations]
        allocation_rows_are_valid = (
            all(line.quantity > 0 for _bill, line in allocations)
            and len(allocation_bill_ids) == len(set(allocation_bill_ids))
        )
        if quantity == item.quantity and allocations and allocation_rows_are_valid:
            allocations.sort(key=lambda pair: (pair[0].position, str(pair[0].pk), pair[1].pk))
            weights = [line.quantity for _bill, line in allocations]
            try:
                expected_subtotals = allocate_total(item.subtotal, weights)
                expected_taxes = allocate_total(item.tax_amount, weights)
            except ValueError:
                report.add_issue(
                    "ERROR",
                    "split_order_item_money_invalid",
                    record_type="restaurant_order_item",
                    record_id=item.pk,
                    message="The source order item has an amount that cannot be split safely.",
                )
            else:
                for (bill, line), expected_subtotal, expected_tax in zip(
                    allocations, expected_subtotals, expected_taxes, strict=True
                ):
                    if (
                        line.subtotal != expected_subtotal
                        or line.tax_amount != expected_tax
                        or line.amount != expected_subtotal + expected_tax
                    ):
                        report.add_issue(
                            "ERROR",
                            "split_bill_item_cent_allocation_mismatch",
                            record_type="restaurant_bill_item",
                            record_id=line.pk,
                            message=(
                                "The bill item does not match the cent-exact allocation "
                                f"for its source item in bill position {bill.position}."
                            ),
                        )

    if bill_subtotal_total != order_subtotal:
        report.add_issue(
            "ERROR",
            "split_bills_subtotal_sum_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message=(
                "The bill subtotals do not sum to the active order subtotal "
                f"(bills={_money(bill_subtotal_total)}, order={_money(order_subtotal)})."
            ),
        )
    if bill_tax_total != order_tax:
        report.add_issue(
            "ERROR",
            "split_bills_tax_sum_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message=(
                "The bill taxes do not sum to the active order tax "
                f"(bills={_money(bill_tax_total)}, order={_money(order_tax)})."
            ),
        )
    if bill_amount_total != order.total_amount:
        report.add_issue(
            "ERROR",
            "split_bills_order_total_mismatch",
            record_type="restaurant_order",
            record_id=order.pk,
            message=(
                "The bill amounts do not sum to the recorded order total "
                f"(bills={_money(bill_amount_total)}, order={_money(order.total_amount)})."
            ),
        )


def collect_split_bill_integrity(
    scope: IntegrityScope, *, max_issues: int = 1000
) -> IntegrityReport:
    """Inspect restaurant orders and split-bill ledgers without modifying them."""
    report = IntegrityReport("split_bill_integrity", scope, max_issues=max_issues)
    for order in _order_queryset(scope).iterator(chunk_size=50):
        report.increment("restaurant_orders")
        _check_split_order(report, order)
    return report
