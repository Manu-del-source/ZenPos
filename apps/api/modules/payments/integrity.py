"""Read-only cross-ledger checks for sales, payments, refunds and M-Pesa.

This module deliberately reports only stable internal row IDs and sanitized
facts. Provider receipts, phone numbers, provider payloads, customer details,
and audit snapshots are never copied into a diagnostic message.
"""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import (
    Count,
    DecimalField,
    Exists,
    F,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce, Lower, Trim

from modules.core.integrity import IntegrityReport, IntegrityScope
from modules.payments.models import (
    IncomingTillTransaction,
    MerchantTillAccount,
    Payment,
    PaymentAttempt,
    WebhookEvent,
)
from modules.sales.models import Sale, SaleItem, SaleReturn, SaleReturnLine

CENT = Decimal("0.01")
ZERO_MONEY = Decimal("0.00")
MONEY_FIELD = DecimalField(max_digits=24, decimal_places=2)


def scoped_sales(scope: IntegrityScope):
    queryset = Sale.objects.all()
    if scope.organization_id is not None:
        queryset = queryset.filter(organization_id=scope.organization_id)
    if scope.branch_id is not None:
        queryset = queryset.filter(branch_id=scope.branch_id)
    if scope.created_from is not None:
        queryset = queryset.filter(created_at__gte=scope.created_from)
    if scope.created_before is not None:
        queryset = queryset.filter(created_at__lt=scope.created_before)
    return queryset


def _sale_facts(queryset):
    sale_items = SaleItem.objects.filter(sale_id=OuterRef("pk"))
    completed = Payment.objects.filter(sale_id=OuterRef("pk"), status=Payment.Status.COMPLETED)
    pending = Payment.objects.filter(sale_id=OuterRef("pk"), status=Payment.Status.PENDING)
    original_tender = Payment.objects.filter(
        sale_id=OuterRef("pk"),
        status__in=(Payment.Status.COMPLETED, Payment.Status.REFUNDED),
    ).exclude(provider_reference__istartswith="refund:")
    completed_returns = SaleReturn.objects.filter(
        sale_id=OuterRef("pk"), status=SaleReturn.Status.COMPLETED
    )

    line_totals = (
        sale_items.order_by()
        .values("sale_id")
        .annotate(subtotal=Sum("subtotal"), tax=Sum("tax_amount"), line_count=Count("pk"))
    )
    completed_totals = completed.order_by().values("sale_id").annotate(
        total=Sum("amount"), payment_count=Count("pk")
    )
    pending_totals = pending.order_by().values("sale_id").annotate(
        total=Sum("amount"), payment_count=Count("pk")
    )
    original_totals = original_tender.order_by().values("sale_id").annotate(total=Sum("amount"))
    refund_totals = (
        completed_returns.order_by()
        .values("sale_id")
        .annotate(total=Sum("refund_amount"))
    )

    money_default = Value(ZERO_MONEY, output_field=MONEY_FIELD)
    return queryset.annotate(
        cashier_organization_id=F("cashier__organization_id"),
        branch_organization_id=F("branch__organization_id"),
        unit_organization_id=F("business_unit__organization_id"),
        unit_branch_id=F("business_unit__branch_id"),
        till_organization_id=F("till__organization_id"),
        till_branch_id=F("till__branch_id"),
        session_organization_id=F("cash_session__organization_id"),
        session_branch_id=F("cash_session__branch_id"),
        session_till_id=F("cash_session__till_id"),
        item_subtotal=Coalesce(
            Subquery(line_totals.values("subtotal")[:1], output_field=MONEY_FIELD),
            money_default,
            output_field=MONEY_FIELD,
        ),
        item_tax=Coalesce(
            Subquery(line_totals.values("tax")[:1], output_field=MONEY_FIELD),
            money_default,
            output_field=MONEY_FIELD,
        ),
        item_count=Coalesce(Subquery(line_totals.values("line_count")[:1]), Value(0)),
        completed_payment_total=Coalesce(
            Subquery(completed_totals.values("total")[:1], output_field=MONEY_FIELD),
            money_default,
            output_field=MONEY_FIELD,
        ),
        completed_payment_count=Coalesce(
            Subquery(completed_totals.values("payment_count")[:1]), Value(0)
        ),
        pending_payment_total=Coalesce(
            Subquery(pending_totals.values("total")[:1], output_field=MONEY_FIELD),
            money_default,
            output_field=MONEY_FIELD,
        ),
        pending_payment_count=Coalesce(
            Subquery(pending_totals.values("payment_count")[:1]), Value(0)
        ),
        original_paid_total=Coalesce(
            Subquery(original_totals.values("total")[:1], output_field=MONEY_FIELD),
            money_default,
            output_field=MONEY_FIELD,
        ),
        completed_refund_total=Coalesce(
            Subquery(refund_totals.values("total")[:1], output_field=MONEY_FIELD),
            money_default,
            output_field=MONEY_FIELD,
        ),
    ).order_by("pk")


def _message_amount(value: Decimal) -> str:
    return f"{value:.2f}"


def _check_sale_rows(report: IntegrityReport, queryset) -> None:
    selected = _sale_facts(queryset)
    for sale in selected.iterator(chunk_size=500):
        report.increment("sales")
        if sale.item_count == 0:
            report.add_issue(
                "ERROR",
                "sale_without_items",
                record_type="sale",
                record_id=sale.pk,
                message="The sale has no recorded sale items.",
            )

        line_total = sale.item_subtotal + sale.item_tax
        expected_total = line_total - sale.discount_amount
        if sale.payment_method not in Sale.PaymentMethod.values:
            report.add_issue(
                "ERROR",
                "sale_payment_method_invalid",
                record_type="sale",
                record_id=sale.pk,
                message="The sale uses an unknown tender method.",
            )
        if sale.status not in Sale.Status.values:
            report.add_issue(
                "ERROR",
                "sale_status_invalid",
                record_type="sale",
                record_id=sale.pk,
                message="The sale uses an unknown lifecycle status.",
            )
        if sale.discount_amount < 0 or sale.discount_amount > line_total:
            report.add_issue(
                "ERROR",
                "sale_discount_invalid",
                record_type="sale",
                record_id=sale.pk,
                message="The recorded discount is outside the sale's item-value range.",
            )
        if sale.tax_amount != sale.item_tax:
            report.add_issue(
                "ERROR",
                "sale_tax_total_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message=(
                    "Recorded sale tax does not equal the tax captured on its items "
                    f"(sale={_message_amount(sale.tax_amount)}, "
                    f"items={_message_amount(sale.item_tax)})."
                ),
            )
        if sale.total_amount != expected_total:
            report.add_issue(
                "ERROR",
                "sale_total_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message=(
                    "Recorded sale total does not equal item subtotal plus tax less discount "
                    f"(sale={_message_amount(sale.total_amount)}, "
                    f"expected={_message_amount(expected_total)})."
                ),
            )
        if sale.total_amount < 0:
            report.add_issue(
                "ERROR",
                "sale_total_negative",
                record_type="sale",
                record_id=sale.pk,
                message="A sale has a negative total.",
            )

        if sale.organization_id is None:
            report.add_issue(
                "WARNING",
                "sale_organization_unattributed",
                record_type="sale",
                record_id=sale.pk,
                message="The sale has no organization attribution (possibly a legacy row).",
            )
        if (
            sale.organization_id is not None
            and sale.cashier_organization_id is not None
            and sale.organization_id != sale.cashier_organization_id
        ):
            report.add_issue(
                "ERROR",
                "sale_cashier_organization_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message="The sale organization does not match its cashier's organization.",
            )
        if (
            sale.organization_id is not None
            and sale.branch_organization_id is not None
            and sale.organization_id != sale.branch_organization_id
        ):
            report.add_issue(
                "ERROR",
                "sale_branch_organization_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message="The sale organization does not match its branch organization.",
            )
        if (
            sale.organization_id is not None
            and sale.unit_organization_id is not None
            and sale.organization_id != sale.unit_organization_id
        ):
            report.add_issue(
                "ERROR",
                "sale_business_unit_organization_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message="The sale organization does not match its business unit.",
            )
        if sale.business_unit_id is not None and sale.unit_branch_id != sale.branch_id:
            report.add_issue(
                "ERROR",
                "sale_business_unit_branch_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message="The sale business unit belongs to a different branch.",
            )
        if (
            sale.till_id is not None
            and (
                sale.till_organization_id != sale.organization_id
                or sale.till_branch_id != sale.branch_id
            )
        ):
            report.add_issue(
                "ERROR",
                "sale_till_scope_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message="The sale's till does not match its organization and branch.",
            )
        if sale.cash_session_id is not None and (
            sale.session_organization_id != sale.organization_id
            or sale.session_branch_id != sale.branch_id
            or (sale.till_id is not None and sale.session_till_id != sale.till_id)
        ):
            report.add_issue(
                "ERROR",
                "sale_cash_session_scope_mismatch",
                record_type="sale",
                record_id=sale.pk,
                message="The sale's cash session does not match its organization, branch, or till.",
            )

        if sale.status == Sale.Status.VOIDED:
            if sale.voided_at is None or sale.voided_by_id is None:
                report.add_issue(
                    "ERROR",
                    "voided_sale_missing_attribution",
                    record_type="sale",
                    record_id=sale.pk,
                    message="A voided sale is missing its timestamp or actor attribution.",
                )
            if sale.completed_payment_total > 0 or sale.pending_payment_count:
                report.add_issue(
                    "ERROR",
                    "voided_sale_has_live_payments",
                    record_type="sale",
                    record_id=sale.pk,
                    message="A voided sale still has completed or pending payment allocations.",
                )
        elif sale.voided_at is not None or sale.voided_by_id is not None:
            report.add_issue(
                "ERROR",
                "active_sale_has_void_attribution",
                record_type="sale",
                record_id=sale.pk,
                message="A non-voided sale has void attribution fields set.",
            )

        allocated = sale.completed_payment_total + sale.pending_payment_total
        if allocated > sale.total_amount and sale.completed_payment_total <= sale.total_amount:
            report.add_issue(
                "ERROR",
                "sale_payment_allocations_exceed_total",
                record_type="sale",
                record_id=sale.pk,
                message=(
                    "Completed and pending payment allocations exceed the sale total "
                    f"(allocated={_message_amount(allocated)}, "
                    f"sale={_message_amount(sale.total_amount)})."
                ),
            )
        if sale.completed_payment_total > sale.total_amount:
            report.add_issue(
                "CRITICAL",
                "sale_overpaid",
                record_type="sale",
                record_id=sale.pk,
                message=(
                    "Completed payments exceed the sale total "
                    f"(paid={_message_amount(sale.completed_payment_total)}, "
                    f"sale={_message_amount(sale.total_amount)})."
                ),
            )
        if sale.pending_payment_count > 1:
            report.add_issue(
                "ERROR",
                "sale_multiple_pending_payments",
                record_type="sale",
                record_id=sale.pk,
                message="The sale has more than one pending payment allocation.",
            )
        if sale.status != Sale.Status.VOIDED and sale.payment_method == Sale.PaymentMethod.CASH:
            if sale.completed_payment_total != sale.total_amount:
                outstanding = sale.total_amount - sale.completed_payment_total
                report.add_issue(
                    "ERROR",
                    "cash_sale_outstanding_balance",
                    record_type="sale",
                    record_id=sale.pk,
                    message=(
                        "A cash sale is not fully represented by completed cash payments "
                        f"(outstanding={_message_amount(outstanding)})."
                    ),
                )

        refundable_limit = min(max(sale.total_amount, ZERO_MONEY), sale.original_paid_total)
        if sale.completed_refund_total > refundable_limit:
            report.add_issue(
                "ERROR",
                "sale_refunds_exceed_refundable_amount",
                record_type="sale",
                record_id=sale.pk,
                message=(
                    "Completed return refunds exceed the amount originally paid or the sale total "
                    f"(refunds={_message_amount(sale.completed_refund_total)}, "
                    f"limit={_message_amount(refundable_limit)})."
                ),
            )


def _scoped_payments(sales_queryset):
    attempts = PaymentAttempt.objects.filter(payment_id=OuterRef("pk"))
    incoming = IncomingTillTransaction.objects.filter(matched_payment_id=OuterRef("pk"))
    return (
        Payment.objects.filter(sale_id__in=sales_queryset.values("pk"))
        .annotate(
            sale_organization_id=F("sale__organization_id"),
            sale_branch_id=F("sale__branch_id"),
            sale_tender_method=F("sale__payment_method"),
            sale_status=F("sale__status"),
            manual_organization_id=F("manual_mpesa_account__organization_id"),
            manual_branch_id=F("manual_mpesa_account__branch_id"),
            manual_branch_organization_id=F("manual_mpesa_account__branch__organization_id"),
            has_attempt=Exists(attempts),
            has_incoming=Exists(incoming),
        )
        .order_by("pk")
    )


def _check_payment_rows(report: IntegrityReport, payments_queryset) -> list[tuple[str, str]]:
    refund_markers: list[tuple[str, str]] = []
    for payment in payments_queryset.values(
        "pk",
        "sale_id",
        "method",
        "amount",
        "currency",
        "status",
        "provider_reference",
        "source",
        "received_by_id",
        "manual_mpesa_account_id",
        "manual_reconciled_by_id",
        "manual_reconciled_at",
        "sale_organization_id",
        "sale_branch_id",
        "sale_tender_method",
        "sale_status",
        "manual_organization_id",
        "manual_branch_id",
        "manual_branch_organization_id",
        "has_attempt",
        "has_incoming",
    ).iterator(chunk_size=1000):
        report.increment("payments")
        reference = (payment["provider_reference"] or "").strip()
        manual = (
            payment["source"] == Payment.Source.MANUAL
            or payment["manual_mpesa_account_id"] is not None
        )
        is_refund = reference.casefold().startswith("refund:")
        if is_refund and reference[7:]:
            refund_markers.append((str(payment["pk"]), reference[7:]))
        elif is_refund:
            report.add_issue(
                "ERROR",
                "refund_payment_reference_invalid",
                record_type="payment",
                record_id=payment["pk"],
                message="A refund payment marker has no return identifier.",
            )

        if payment["method"] not in Payment.Method.values:
            report.add_issue(
                "ERROR",
                "payment_method_invalid",
                record_type="payment",
                record_id=payment["pk"],
                message="The payment uses an unknown payment method.",
            )
        if payment["status"] not in Payment.Status.values:
            report.add_issue(
                "ERROR",
                "payment_status_invalid",
                record_type="payment",
                record_id=payment["pk"],
                message="The payment uses an unknown status.",
            )
        if payment["amount"] <= 0:
            report.add_issue(
                "ERROR",
                "payment_amount_nonpositive",
                record_type="payment",
                record_id=payment["pk"],
                message="A payment allocation must have a positive amount.",
            )
        if payment["currency"] != "KES":
            report.add_issue(
                "ERROR",
                "payment_currency_unexpected",
                record_type="payment",
                record_id=payment["pk"],
                message="The payment currency is not the installation's expected KES currency.",
            )
        if not is_refund and payment["method"] == Payment.Method.CASH:
            if payment["sale_tender_method"] not in (
                Sale.PaymentMethod.CASH,
                Sale.PaymentMethod.SPLIT,
            ):
                report.add_issue(
                    "ERROR",
                    "payment_method_sale_mismatch",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="The cash payment method is incompatible with the sale tender method.",
                )
        elif not is_refund and payment["method"] == Payment.Method.MPESA:
            if payment["sale_tender_method"] not in (
                Sale.PaymentMethod.MPESA,
                Sale.PaymentMethod.SPLIT,
            ):
                report.add_issue(
                    "ERROR",
                    "payment_method_sale_mismatch",
                    record_type="payment",
                    record_id=payment["pk"],
                    message=(
                        "The M-Pesa payment method is incompatible with the sale tender method."
                    ),
                )

        if payment["sale_status"] == Sale.Status.VOIDED and payment["status"] in (
            Payment.Status.COMPLETED,
            Payment.Status.PENDING,
        ):
            report.add_issue(
                "ERROR",
                "live_payment_on_voided_sale",
                record_type="payment",
                record_id=payment["pk"],
                message="A voided sale has a completed or pending payment.",
            )

        if payment["source"] not in ("", *Payment.Source.values):
            report.add_issue(
                "ERROR",
                "payment_source_invalid",
                record_type="payment",
                record_id=payment["pk"],
                message="The payment has an unknown confirmation source.",
            )
        if manual:
            if (
                payment["method"] != Payment.Method.MPESA
                or payment["status"] not in (Payment.Status.COMPLETED, Payment.Status.REFUNDED)
                or payment["received_by_id"] is None
                or (
                    payment["manual_mpesa_account_id"] is not None
                    and payment["source"] == Payment.Source.API
                )
                or is_refund
            ):
                report.add_issue(
                    "ERROR",
                    "manual_mpesa_payment_invalid",
                    record_type="payment",
                    record_id=payment["pk"],
                    message=(
                        "A manual M-Pesa payment has an invalid method, status, "
                        "or cashier attribution."
                    ),
                )
            if payment["manual_mpesa_account_id"] is not None and (
                payment["manual_organization_id"] != payment["sale_organization_id"]
            ):
                report.add_issue(
                    "ERROR",
                    "manual_mpesa_organization_mismatch",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="The manual M-Pesa account belongs to another organization.",
                )
            if (
                payment["manual_branch_id"] is not None
                and payment["manual_branch_id"] != payment["sale_branch_id"]
            ):
                report.add_issue(
                    "ERROR",
                    "manual_mpesa_branch_mismatch",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="The manual M-Pesa account belongs to another branch.",
                )
            if (
                payment["manual_branch_id"] is not None
                and payment["manual_branch_organization_id"]
                != payment["manual_organization_id"]
            ):
                report.add_issue(
                    "ERROR",
                    "manual_mpesa_account_scope_mismatch",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="The manual M-Pesa account branch does not match its organization.",
                )
            if payment["has_attempt"]:
                report.add_issue(
                    "ERROR",
                    "manual_mpesa_has_provider_attempt",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="A staff-attested M-Pesa payment also has a provider STK attempt.",
                )

        reconciliation_has_actor = payment["manual_reconciled_by_id"] is not None
        reconciliation_has_time = payment["manual_reconciled_at"] is not None
        if reconciliation_has_actor != reconciliation_has_time or (
            (reconciliation_has_actor or reconciliation_has_time) and not manual
        ):
            report.add_issue(
                "ERROR",
                "manual_mpesa_review_incomplete",
                record_type="payment",
                record_id=payment["pk"],
                message="Manual M-Pesa statement-review attribution is incomplete or orphaned.",
            )

        if payment["method"] == Payment.Method.MPESA:
            if payment["status"] == Payment.Status.COMPLETED and not reference and not manual:
                report.add_issue(
                    "ERROR",
                    "completed_mpesa_missing_reference",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="A completed M-Pesa payment has no provider reference.",
                )
            sources = sum(
                (
                    bool(payment["has_attempt"]),
                    manual,
                    bool(payment["has_incoming"]),
                )
            )
            if payment["status"] == Payment.Status.PENDING and not payment["has_attempt"]:
                report.add_issue(
                    "ERROR",
                    "pending_mpesa_missing_attempt",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="A pending M-Pesa payment has no provider attempt record.",
                )
            if payment["status"] == Payment.Status.COMPLETED and sources == 0:
                report.add_issue(
                    "ERROR",
                    "completed_mpesa_missing_evidence",
                    record_type="payment",
                    record_id=payment["pk"],
                    message=(
                        "A completed M-Pesa payment has no STK, C2B, or "
                        "manual-confirmation evidence."
                    ),
                )
            if payment["status"] == Payment.Status.FAILED and not payment["has_attempt"]:
                report.add_issue(
                    "ERROR",
                    "failed_mpesa_missing_attempt",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="A failed M-Pesa payment has no provider attempt record.",
                )
            if sources > 1:
                report.add_issue(
                    "ERROR",
                    "mpesa_payment_multiple_sources",
                    record_type="payment",
                    record_id=payment["pk"],
                    message="The M-Pesa payment is linked to more than one settlement source.",
                )
        elif payment["has_attempt"]:
            report.add_issue(
                "ERROR",
                "non_mpesa_payment_has_attempt",
                record_type="payment",
                record_id=payment["pk"],
                message="A non-M-Pesa payment has a provider attempt record.",
            )

        if payment["method"] == Payment.Method.CASH and payment["status"] in (
            Payment.Status.PENDING,
            Payment.Status.FAILED,
        ):
            report.add_issue(
                "ERROR",
                "cash_payment_has_provider_status",
                record_type="payment",
                record_id=payment["pk"],
                message="A cash payment has a pending or failed provider-style status.",
            )

    return refund_markers


def _check_payment_attempts(report: IntegrityReport, payments_queryset) -> None:
    attempts = (
        PaymentAttempt.objects.filter(payment_id__in=payments_queryset.values("pk"))
        .annotate(
            payment_status=F("payment__status"),
            payment_method=F("payment__method"),
            payment_amount=F("payment__amount"),
        )
        .order_by("payment_id", "attempt_number", "pk")
    )
    latest_by_payment: dict[str, dict] = {}
    expected_next: dict[str, int] = defaultdict(lambda: 1)
    for attempt in attempts.values(
        "pk",
        "payment_id",
        "attempt_number",
        "provider",
        "checkout_request_id",
        "provider_amount",
        "status",
        "payment_status",
        "payment_method",
        "payment_amount",
    ).iterator(chunk_size=1000):
        report.increment("payment_attempts")
        payment_id = str(attempt["payment_id"])
        if attempt["attempt_number"] != expected_next[payment_id]:
            report.add_issue(
                "ERROR",
                "payment_attempt_number_gap",
                record_type="payment_attempt",
                record_id=attempt["pk"],
                message="The payment attempt sequence is not contiguous from one.",
            )
            expected_next[payment_id] = attempt["attempt_number"] + 1
        else:
            expected_next[payment_id] += 1

        if attempt["payment_method"] != Payment.Method.MPESA or attempt["provider"] != "MPESA":
            report.add_issue(
                "ERROR",
                "payment_attempt_provider_mismatch",
                record_type="payment_attempt",
                record_id=attempt["pk"],
                message="The provider attempt is not attached to an M-Pesa payment.",
            )
        if attempt["provider_amount"] <= 0:
            report.add_issue(
                "ERROR",
                "payment_attempt_amount_invalid",
                record_type="payment_attempt",
                record_id=attempt["pk"],
                message="The recorded provider amount is not positive.",
            )
        if attempt["checkout_request_id"]:
            expected_provider_amount = attempt["payment_amount"].quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
            if attempt["provider_amount"] != expected_provider_amount:
                report.add_issue(
                    "ERROR",
                    "mpesa_provider_amount_mismatch",
                    record_type="payment_attempt",
                    record_id=attempt["pk"],
                    message=(
                        "The recorded STK amount does not match the rounded payment amount "
                        f"(attempt={_message_amount(attempt['provider_amount'])}, "
                        f"expected={_message_amount(expected_provider_amount)})."
                    ),
                )
        elif attempt["payment_status"] in (Payment.Status.COMPLETED, Payment.Status.REFUNDED):
            report.add_issue(
                "ERROR",
                "settled_mpesa_missing_checkout_id",
                record_type="payment_attempt",
                record_id=attempt["pk"],
                message="A settled M-Pesa payment attempt has no checkout request identifier.",
            )
        elif attempt["payment_status"] == Payment.Status.PENDING:
            report.add_issue(
                "WARNING",
                "pending_mpesa_missing_checkout_id",
                record_type="payment_attempt",
                record_id=attempt["pk"],
                message=(
                    "The pending provider attempt has no checkout request identifier; "
                    "outcome needs review."
                ),
            )

        latest_by_payment[payment_id] = attempt

    report.checked["payment_attempts"] = report.checked.get("payment_attempts", 0)
    for _payment_id, attempt in latest_by_payment.items():
        payment_status = attempt["payment_status"]
        attempt_status = attempt["status"]
        allowed = {
            Payment.Status.PENDING: {Payment.Status.PENDING},
            Payment.Status.COMPLETED: {Payment.Status.COMPLETED},
            Payment.Status.FAILED: {Payment.Status.FAILED},
            # A provider attempt records that the charge completed; the payment
            # can later be marked REFUNDED without rewriting provider history.
            Payment.Status.REFUNDED: {Payment.Status.COMPLETED, Payment.Status.REFUNDED},
        }.get(payment_status, set())
        if attempt_status not in allowed:
            report.add_issue(
                "ERROR",
                "payment_attempt_outcome_mismatch",
                record_type="payment_attempt",
                record_id=attempt["pk"],
                message="The latest provider attempt status conflicts with its payment status.",
            )

    checkout_duplicates = (
        PaymentAttempt.objects.filter(
            payment_id__in=payments_queryset.values("pk")
        )
        .exclude(checkout_request_id="")
        .order_by()
        .values("checkout_request_id")
        .annotate(row_count=Count("pk"))
        .filter(row_count__gt=1)
    )
    for duplicate in checkout_duplicates.iterator(chunk_size=200):
        ids = PaymentAttempt.objects.filter(
            payment_id__in=payments_queryset.values("pk"),
            checkout_request_id=duplicate["checkout_request_id"],
        ).values_list("pk", flat=True)
        for attempt_id in ids.iterator(chunk_size=200):
            report.add_issue(
                "CRITICAL",
                "duplicate_mpesa_checkout_request",
                record_type="payment_attempt",
                record_id=attempt_id,
                message="The provider checkout request identifier is used by multiple attempts.",
            )


def _check_sale_items_and_returns(report: IntegrityReport, sales_queryset) -> dict[str, dict]:
    return_rows: dict[str, dict] = {}
    return_lines = (
        SaleReturnLine.objects.filter(sale_return__sale_id__in=sales_queryset.values("pk"))
        .annotate(
            return_sale_id=F("sale_return__sale_id"),
            sale_item_sale_id=F("sale_item__sale_id"),
            sale_item_product_id=F("sale_item__product_id"),
            sale_item_quantity=F("sale_item__quantity"),
            sale_item_unit_price=F("sale_item__unit_price"),
        )
        .order_by("pk")
    )
    for line in return_lines.values(
        "pk",
        "sale_return_id",
        "return_sale_id",
        "sale_item_id",
        "sale_item_sale_id",
        "product_id",
        "sale_item_product_id",
        "original_quantity",
        "already_returned",
        "sale_item_quantity",
        "quantity",
        "unit_price",
        "sale_item_unit_price",
        "line_amount",
    ).iterator(chunk_size=1000):
        report.increment("sale_return_lines")
        if line["sale_item_sale_id"] != line["return_sale_id"]:
            report.add_issue(
                "ERROR",
                "return_line_cross_sale_reference",
                record_type="sale_return_line",
                record_id=line["pk"],
                message="The return line references a sale item from another sale.",
            )
        if line["product_id"] != line["sale_item_product_id"]:
            report.add_issue(
                "ERROR",
                "return_line_product_mismatch",
                record_type="sale_return_line",
                record_id=line["pk"],
                message="The return line product does not match its sale item.",
            )
        if line["original_quantity"] != line["sale_item_quantity"]:
            report.add_issue(
                "ERROR",
                "return_line_quantity_snapshot_mismatch",
                record_type="sale_return_line",
                record_id=line["pk"],
                message="The return line's original quantity differs from the sale item.",
            )
        if line["unit_price"] != line["sale_item_unit_price"]:
            report.add_issue(
                "ERROR",
                "return_line_price_snapshot_mismatch",
                record_type="sale_return_line",
                record_id=line["pk"],
                message="The return line's unit price differs from the sale item snapshot.",
            )
        if (
            line["quantity"] <= 0
            or line["already_returned"] < 0
            or line["already_returned"] + line["quantity"] > line["original_quantity"]
        ):
            report.add_issue(
                "ERROR",
                "return_line_quantity_invalid",
                record_type="sale_return_line",
                record_id=line["pk"],
                message="The return line quantity is outside its available original sale quantity.",
            )
        expected_line_amount = (line["unit_price"] * line["quantity"]).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        if line["line_amount"] != expected_line_amount:
            report.add_issue(
                "ERROR",
                "return_line_amount_mismatch",
                record_type="sale_return_line",
                record_id=line["pk"],
                message=(
                    "The return line amount does not equal unit price times quantity "
                    f"(recorded={_message_amount(line['line_amount'])}, "
                    f"expected={_message_amount(expected_line_amount)})."
                ),
            )

    return_lines_for_return = SaleReturnLine.objects.filter(
        sale_return_id=OuterRef("pk")
    )
    line_totals = (
        return_lines_for_return.order_by()
        .values("sale_return_id")
        .annotate(total=Sum("line_amount"), count=Count("pk"))
    )
    returns = (
        SaleReturn.objects.filter(sale_id__in=sales_queryset.values("pk"))
        .annotate(
            sale_organization_id=F("sale__organization_id"),
            sale_branch_id=F("sale__branch_id"),
            line_total=Coalesce(
                Subquery(line_totals.values("total")[:1], output_field=MONEY_FIELD),
                Value(ZERO_MONEY, output_field=MONEY_FIELD),
                output_field=MONEY_FIELD,
            ),
            line_count=Coalesce(Subquery(line_totals.values("count")[:1]), Value(0)),
        )
        .order_by("pk")
    )
    for ret in returns.values(
        "pk",
        "sale_id",
        "number",
        "status",
        "refund_method",
        "refund_amount",
        "organization_id",
        "branch_id",
        "sale_organization_id",
        "sale_branch_id",
        "authorized_by_id",
        "authorized_at",
        "completed_by_id",
        "completed_at",
        "line_total",
        "line_count",
    ).iterator(chunk_size=1000):
        report.increment("sale_returns")
        number_key = ret["number"].casefold()
        if number_key in return_rows:
            for duplicate_id in (return_rows[number_key]["id"], ret["pk"]):
                report.add_issue(
                    "CRITICAL",
                    "duplicate_return_number_case_insensitive",
                    record_type="sale_return",
                    record_id=duplicate_id,
                    message="Multiple returns use the same number ignoring letter case.",
                )
        return_rows[number_key] = {
            "id": ret["pk"],
            "sale_id": ret["sale_id"],
            "status": ret["status"],
            "method": ret["refund_method"],
            "amount": ret["refund_amount"],
        }
        if ret["line_count"] == 0:
            report.add_issue(
                "ERROR",
                "return_without_lines",
                record_type="sale_return",
                record_id=ret["pk"],
                message="The return has no recorded return lines.",
            )
        if ret["line_total"] != ret["refund_amount"]:
            report.add_issue(
                "ERROR",
                "return_amount_mismatch",
                record_type="sale_return",
                record_id=ret["pk"],
                message=(
                    "The return amount does not equal the sum of its lines "
                    f"(recorded={_message_amount(ret['refund_amount'])}, "
                    f"lines={_message_amount(ret['line_total'])})."
                ),
            )
        if ret["refund_amount"] < 0:
            report.add_issue(
                "ERROR",
                "return_amount_negative",
                record_type="sale_return",
                record_id=ret["pk"],
                message="The return has a negative refund amount.",
            )
        if (
            ret["status"] == SaleReturn.Status.COMPLETED
            and ret["refund_method"] == SaleReturn.RefundMethod.MPESA
            and ret["refund_amount"] > 0
        ):
            report.add_issue(
                "WARNING",
                "completed_mpesa_refund_requires_provider_verification",
                record_type="sale_return",
                record_id=ret["pk"],
                message=(
                    "A completed M-Pesa refund has no locally verifiable provider-reversal "
                    "record. Verify it against the merchant statement and retain review evidence "
                    "in the client restricted reconciliation records."
                ),
            )
        if (
            ret["organization_id"] != ret["sale_organization_id"]
            or ret["branch_id"] != ret["sale_branch_id"]
        ):
            report.add_issue(
                "ERROR",
                "return_sale_scope_mismatch",
                record_type="sale_return",
                record_id=ret["pk"],
                message="The return organization or branch does not match its sale.",
            )
        if ret["status"] not in SaleReturn.Status.values:
            report.add_issue(
                "ERROR",
                "return_status_invalid",
                record_type="sale_return",
                record_id=ret["pk"],
                message="The return uses an unknown status.",
            )
        if ret["refund_method"] not in SaleReturn.RefundMethod.values:
            report.add_issue(
                "ERROR",
                "return_method_invalid",
                record_type="sale_return",
                record_id=ret["pk"],
                message="The return uses an unknown refund method.",
            )
        if ret["status"] in (SaleReturn.Status.AUTHORIZED, SaleReturn.Status.COMPLETED):
            if ret["authorized_by_id"] is None or ret["authorized_at"] is None:
                report.add_issue(
                    "ERROR",
                    "return_authorization_attribution_missing",
                    record_type="sale_return",
                    record_id=ret["pk"],
                    message=(
                        "An authorized or completed return is missing authorization attribution."
                    ),
                )
        if ret["status"] == SaleReturn.Status.COMPLETED:
            if ret["completed_by_id"] is None or ret["completed_at"] is None:
                report.add_issue(
                    "ERROR",
                    "completed_return_attribution_missing",
                    record_type="sale_return",
                    record_id=ret["pk"],
                    message="A completed return is missing completion attribution.",
                )
        elif ret["completed_by_id"] is not None or ret["completed_at"] is not None:
            report.add_issue(
                "ERROR",
                "incomplete_return_has_completion_attribution",
                record_type="sale_return",
                record_id=ret["pk"],
                message="A non-completed return has completion attribution fields set.",
            )

    sale_items = SaleItem.objects.filter(sale_id__in=sales_queryset.values("pk"))
    completed_lines = SaleReturnLine.objects.filter(
        sale_item_id=OuterRef("pk"), sale_return__status=SaleReturn.Status.COMPLETED
    )
    returned_totals = (
        completed_lines.order_by()
        .values("sale_item_id")
        .annotate(total=Sum("quantity"))
        .values("total")[:1]
    )
    for item in sale_items.annotate(
        completed_quantity=Coalesce(
            Subquery(returned_totals),
            Value(Decimal("0.000")),
        ),
        sale_organization_id=F("sale__organization_id"),
        product_organization_id=F("product__organization_id"),
    ).values(
        "pk",
        "quantity",
        "quantity_returned",
        "completed_quantity",
        "unit_price",
        "unit_cost",
        "subtotal",
        "tax_amount",
        "sale_organization_id",
        "product_organization_id",
    ).iterator(chunk_size=1000):
        report.increment("sale_items")
        if (
            item["quantity"] <= 0
            or item["unit_price"] < 0
            or (item["unit_cost"] is not None and item["unit_cost"] < 0)
            or item["subtotal"] < 0
            or item["tax_amount"] < 0
        ):
            report.add_issue(
                "ERROR",
                "sale_item_money_or_quantity_invalid",
                record_type="sale_item",
                record_id=item["pk"],
                message="A sale item has a negative money value or non-positive quantity.",
            )
        if (
            item["sale_organization_id"] is not None
            and item["product_organization_id"] != item["sale_organization_id"]
        ):
            report.add_issue(
                "ERROR",
                "sale_item_product_scope_mismatch",
                record_type="sale_item",
                record_id=item["pk"],
                message="The sale item product belongs to another organization.",
            )
        if item["quantity_returned"] != item["completed_quantity"]:
            report.add_issue(
                "ERROR",
                "sale_item_return_quantity_mismatch",
                record_type="sale_item",
                record_id=item["pk"],
                message=(
                    "The sale item's returned quantity does not equal completed return lines "
                    f"(recorded={item['quantity_returned']}, "
                    f"returns={item['completed_quantity']})."
                ),
            )
        if item["quantity_returned"] < 0 or item["quantity_returned"] > item["quantity"]:
            report.add_issue(
                "ERROR",
                "sale_item_return_quantity_invalid",
                record_type="sale_item",
                record_id=item["pk"],
                message="The cumulative returned quantity exceeds the sale item quantity.",
            )

    return return_rows


def _scoped_incoming_transactions(scope: IntegrityScope):
    queryset = IncomingTillTransaction.objects.all()
    if scope.organization_id is not None:
        queryset = queryset.filter(account__organization_id=scope.organization_id)
    if scope.branch_id is not None:
        queryset = queryset.filter(
            Q(account__branch_id=scope.branch_id) | Q(matched_sale__branch_id=scope.branch_id)
        )
    if scope.created_from is not None:
        queryset = queryset.filter(transaction_time__gte=scope.created_from)
    if scope.created_before is not None:
        queryset = queryset.filter(transaction_time__lt=scope.created_before)
    return queryset


def _check_merchant_accounts(report: IntegrityReport, scope: IntegrityScope) -> None:
    accounts = MerchantTillAccount.objects.annotate(
        branch_organization_id=F("branch__organization_id")
    )
    if scope.organization_id is not None:
        accounts = accounts.filter(organization_id=scope.organization_id)
    if scope.branch_id is not None:
        accounts = accounts.filter(Q(branch_id=scope.branch_id) | Q(branch__isnull=True))
    for account in accounts.values(
        "pk", "organization_id", "branch_id", "branch_organization_id", "environment"
    ).iterator(chunk_size=500):
        report.increment("merchant_accounts")
        if (
            account["branch_id"] is not None
            and account["branch_organization_id"] != account["organization_id"]
        ):
            report.add_issue(
                "ERROR",
                "merchant_account_scope_mismatch",
                record_type="merchant_till_account",
                record_id=account["pk"],
                message="The merchant till account branch belongs to another organization.",
            )
        if account["environment"] not in MerchantTillAccount.Environment.values:
            report.add_issue(
                "ERROR",
                "merchant_account_environment_invalid",
                record_type="merchant_till_account",
                record_id=account["pk"],
                message="The merchant till account uses an unknown environment.",
            )


def _check_incoming_transactions(report: IntegrityReport, scope: IntegrityScope) -> None:
    payment_reference = (
        Payment.objects.filter(
            method=Payment.Method.MPESA,
            provider_reference__iexact=OuterRef("receipt_number"),
        )
        .exclude(provider_reference__istartswith="refund:")
    )
    rows = (
        _scoped_incoming_transactions(scope)
        .annotate(
            account_organization_id=F("account__organization_id"),
            account_branch_id=F("account__branch_id"),
            account_branch_organization_id=F("account__branch__organization_id"),
            sale_organization_id=F("matched_sale__organization_id"),
            sale_branch_id=F("matched_sale__branch_id"),
            payment_sale_id=F("matched_payment__sale_id"),
            payment_method=F("matched_payment__method"),
            payment_status=F("matched_payment__status"),
            payment_amount=F("matched_payment__amount"),
            payment_currency=F("matched_payment__currency"),
            payment_reference=F("matched_payment__provider_reference"),
            has_payment_reference=Exists(payment_reference),
        )
        .order_by("pk")
    )
    for row in rows.values(
        "pk",
        "receipt_number",
        "amount",
        "currency",
        "status",
        "account_organization_id",
        "account_branch_id",
        "account_branch_organization_id",
        "matched_sale_id",
        "matched_payment_id",
        "matched_by_id",
        "matched_at",
        "sale_organization_id",
        "sale_branch_id",
        "payment_sale_id",
        "payment_method",
        "payment_status",
        "payment_amount",
        "payment_currency",
        "payment_reference",
        "has_payment_reference",
    ).iterator(chunk_size=1000):
        report.increment("incoming_till_transactions")
        receipt = (row["receipt_number"] or "").strip()
        if not receipt or len(receipt) > 64:
            report.add_issue(
                "ERROR",
                "incoming_receipt_invalid",
                record_type="incoming_till_transaction",
                record_id=row["pk"],
                message="The incoming transaction has a missing or invalid receipt field.",
            )
        if row["amount"] <= 0 or row["currency"] != "KES":
            report.add_issue(
                "ERROR",
                "incoming_amount_or_currency_invalid",
                record_type="incoming_till_transaction",
                record_id=row["pk"],
                message="The incoming transaction is not a positive KES payment.",
            )
        if (
            row["account_branch_id"] is not None
            and row["account_branch_organization_id"] != row["account_organization_id"]
        ):
            report.add_issue(
                "ERROR",
                "incoming_account_scope_mismatch",
                record_type="incoming_till_transaction",
                record_id=row["pk"],
                message=(
                    "The incoming transaction's merchant branch belongs to another organization."
                ),
            )
        if row["status"] not in IncomingTillTransaction.Status.values:
            report.add_issue(
                "ERROR",
                "incoming_transaction_status_invalid",
                record_type="incoming_till_transaction",
                record_id=row["pk"],
                message="The incoming transaction uses an unknown status.",
            )

        matched = row["status"] == IncomingTillTransaction.Status.MATCHED
        relationship_fields = (
            row["matched_sale_id"],
            row["matched_payment_id"],
            row["matched_by_id"],
            row["matched_at"],
        )
        if matched:
            if any(value is None for value in relationship_fields):
                report.add_issue(
                    "ERROR",
                    "matched_incoming_transaction_incomplete",
                    record_type="incoming_till_transaction",
                    record_id=row["pk"],
                    message=(
                        "A matched incoming transaction is missing sale, payment, or attribution "
                        "links."
                    ),
                )
            if row["matched_sale_id"] is not None and (
                row["sale_organization_id"] != row["account_organization_id"]
                or (
                    row["account_branch_id"] is not None
                    and row["sale_branch_id"] != row["account_branch_id"]
                )
            ):
                report.add_issue(
                    "ERROR",
                    "incoming_transaction_sale_scope_mismatch",
                    record_type="incoming_till_transaction",
                    record_id=row["pk"],
                    message="The matched sale does not match the merchant account scope.",
                )
            if row["matched_payment_id"] is not None and (
                row["payment_sale_id"] != row["matched_sale_id"]
                or row["payment_method"] != Payment.Method.MPESA
                or row["payment_status"] != Payment.Status.COMPLETED
                or row["payment_amount"] != row["amount"]
                or row["payment_currency"] != row["currency"]
                or (row["payment_reference"] or "").casefold() != receipt.casefold()
            ):
                report.add_issue(
                    "ERROR",
                    "incoming_transaction_payment_mismatch",
                    record_type="incoming_till_transaction",
                    record_id=row["pk"],
                    message="The matched payment does not agree with the incoming transaction.",
                )
        elif any(value is not None for value in relationship_fields):
            report.add_issue(
                "ERROR",
                "unmatched_incoming_transaction_has_links",
                record_type="incoming_till_transaction",
                record_id=row["pk"],
                message="A non-matched incoming transaction has settlement links or attribution.",
            )

        payment_reference_matches_link = (
            row["matched_payment_id"] is not None
            and (row["payment_reference"] or "").casefold() == receipt.casefold()
        )
        if row["has_payment_reference"] and not payment_reference_matches_link:
            report.add_issue(
                "ERROR",
                "incoming_receipt_already_used",
                record_type="incoming_till_transaction",
                record_id=row["pk"],
                message=(
                    "The incoming provider receipt is also assigned to an unrelated M-Pesa "
                    "payment."
                ),
            )
        if row["status"] == IncomingTillTransaction.Status.DUPLICATE_REVIEW:
            report.add_issue(
                "WARNING",
                "incoming_transaction_requires_duplicate_review",
                record_type="incoming_till_transaction",
                record_id=row["pk"],
                message="The incoming transaction is explicitly queued for duplicate review.",
            )


def _emit_duplicate_payment_references(report: IntegrityReport, payments_queryset) -> None:
    normalized = (
        payments_queryset.filter(method=Payment.Method.MPESA)
        .order_by()
        .annotate(reference_key=Lower(Trim("provider_reference")))
        .filter(reference_key__gt="")
        .exclude(reference_key__startswith="refund:")
    )
    duplicates = (
        normalized.values("reference_key")
        .annotate(row_count=Count("pk"))
        .filter(row_count__gt=1)
    )
    for duplicate in duplicates.iterator(chunk_size=200):
        ids = (
            normalized.filter(reference_key=duplicate["reference_key"])
            .values_list("pk", flat=True)
        )
        for payment_id in ids.iterator(chunk_size=200):
            report.add_issue(
                "CRITICAL",
                "duplicate_mpesa_provider_reference",
                record_type="payment",
                record_id=payment_id,
                message=(
                    "The provider transaction reference appears on multiple payments; "
                    f"{duplicate['row_count']} payment rows are affected."
                ),
            )


def _emit_duplicate_incoming_references(report: IntegrityReport, incoming_queryset) -> None:
    normalized = (
        incoming_queryset.order_by()
        .annotate(reference_key=Lower(Trim("receipt_number")))
        .filter(reference_key__gt="")
    )
    duplicates = (
        normalized.values("reference_key")
        .annotate(row_count=Count("pk"))
        .filter(row_count__gt=1)
    )
    for duplicate in duplicates.iterator(chunk_size=200):
        ids = normalized.filter(reference_key=duplicate["reference_key"]).values_list(
            "pk", flat=True
        )
        for transaction_id in ids.iterator(chunk_size=200):
            report.add_issue(
                "ERROR",
                "duplicate_incoming_mpesa_receipt",
                record_type="incoming_till_transaction",
                record_id=transaction_id,
                message=(
                    "The provider receipt appears on multiple incoming transactions; "
                    f"{duplicate['row_count']} records are affected."
                ),
            )


def _check_refund_payment_links(
    report: IntegrityReport,
    refund_markers: list[tuple[str, str]],
    returns_by_number: dict[str, dict],
) -> None:
    refund_payments: dict[str, list[dict]] = defaultdict(list)
    marker_rows = [(payment_id, number.strip()) for payment_id, number in refund_markers]
    marker_numbers = {number.casefold() for _payment_id, number in marker_rows if number}
    unresolved_numbers = marker_numbers - set(returns_by_number)
    external_returns = {}
    if unresolved_numbers:
        ReturnModel = SaleReturn
        for row in (
            ReturnModel.objects.annotate(number_key=Lower("number"))
            .filter(number_key__in=unresolved_numbers)
            .values("pk", "number", "sale_id", "status", "refund_method", "refund_amount")
            .iterator(chunk_size=500)
        ):
            external_returns[row["number"].casefold()] = {
                "id": row["pk"],
                "sale_id": row["sale_id"],
                "status": row["status"],
                "method": row["refund_method"],
                "amount": row["refund_amount"],
            }
    returns_lookup = {**external_returns, **returns_by_number}

    for payment_id, raw_number in marker_rows:
        number = raw_number.casefold()
        if not number or number not in returns_lookup:
            report.add_issue(
                "ERROR",
                "refund_payment_orphaned",
                record_type="payment",
                record_id=payment_id,
                message="A refund payment marker does not reference an existing return.",
            )
            continue

    # Fetch the actual refund-payment columns in one query rather than exposing
    # their provider-reference values in the report.
    payment_ids = [payment_id for payment_id, _number in marker_rows]
    details = {
        str(row["pk"]): row
        for row in Payment.objects.filter(pk__in=payment_ids).values(
            "pk", "sale_id", "method", "amount", "status", "received_by_id"
        )
    }
    for payment_id, raw_number in marker_rows:
        number = raw_number.casefold()
        ret = returns_lookup.get(number)
        payment = details.get(payment_id)
        if ret is None or payment is None:
            continue
        report.increment("refund_payment_links")
        if payment["status"] != Payment.Status.REFUNDED:
            report.add_issue(
                "ERROR",
                "refund_payment_status_invalid",
                record_type="payment",
                record_id=payment_id,
                message="A return refund payment marker is not in REFUNDED status.",
            )
        if payment["sale_id"] != ret["sale_id"]:
            report.add_issue(
                "ERROR",
                "refund_payment_sale_mismatch",
                record_type="payment",
                record_id=payment_id,
                message="The refund payment belongs to a different sale than its return.",
            )
        if payment["amount"] != ret["amount"]:
            report.add_issue(
                "ERROR",
                "refund_payment_amount_mismatch",
                record_type="payment",
                record_id=payment_id,
                message="The refund payment amount does not match its return amount.",
            )
        expected_method = (
            Payment.Method.MPESA
            if ret["method"] == SaleReturn.RefundMethod.MPESA
            else Payment.Method.CASH
        )
        if (
            ret["method"] == SaleReturn.RefundMethod.STORE_CREDIT
            or payment["method"] != expected_method
        ):
            report.add_issue(
                "ERROR",
                "refund_payment_method_mismatch",
                record_type="payment",
                record_id=payment_id,
                message="The refund payment method does not match its return method.",
            )
        refund_payments[number].append(
            {
                "payment_id": payment_id,
                "sale_id": payment["sale_id"],
                "status": payment["status"],
                "method": payment["method"],
                "amount": payment["amount"],
            }
        )

    for number, ret in returns_by_number.items():
        associated = refund_payments.get(number, [])
        should_have_payment = (
            ret["status"] == SaleReturn.Status.COMPLETED
            and ret["method"] != SaleReturn.RefundMethod.STORE_CREDIT
            and ret["amount"] > 0
        )
        if should_have_payment and len(associated) != 1:
            report.add_issue(
                "ERROR",
                "completed_return_refund_payment_count",
                record_type="sale_return",
                record_id=ret["id"],
                message=(
                    "A completed cash or M-Pesa return must have exactly one refund payment row."
                ),
            )
        if not should_have_payment and associated:
            report.add_issue(
                "ERROR",
                "return_has_unexpected_refund_payment",
                record_type="sale_return",
                record_id=ret["id"],
                message="The return has a refund payment despite its status, method, or amount.",
            )

    for number, associated in refund_payments.items():
        if len(associated) > 1 and number in returns_by_number:
            report.add_issue(
                "ERROR",
                "duplicate_return_refund_payment",
                record_type="sale_return",
                record_id=returns_by_number[number]["id"],
                message="More than one refund payment row references the same return.",
            )


def _check_unprocessed_webhooks(report: IntegrityReport, scope: IntegrityScope) -> None:
    # Webhook events are intentionally minimized and have no organization FK.
    # Only report them when the scope can include the whole local database;
    # do not infer a tenant from callback payloads.
    if scope.organization_id is not None or scope.branch_id is not None:
        return
    events = WebhookEvent.objects.filter(provider__iexact="MPESA", processed_at__isnull=True)
    if scope.created_from is not None:
        events = events.filter(created_at__gte=scope.created_from)
    if scope.created_before is not None:
        events = events.filter(created_at__lt=scope.created_before)
    for event_id in events.order_by("pk").values_list("pk", flat=True).iterator(chunk_size=1000):
        report.increment("unprocessed_mpesa_webhook_events")
        report.add_issue(
            "ERROR",
            "unprocessed_mpesa_webhook_event",
            record_type="webhook_event",
            record_id=event_id,
            message="A persisted M-Pesa callback event has no processed timestamp.",
        )


def collect_financial_integrity(
    scope: IntegrityScope, *, max_issues: int = 1000
) -> IntegrityReport:
    """Collect findings without writing, mutating or locking financial rows."""
    report = IntegrityReport("financial_integrity", scope, max_issues=max_issues)
    sales_queryset = scoped_sales(scope)
    _check_sale_rows(report, sales_queryset)

    payments_queryset = _scoped_payments(sales_queryset)
    refund_markers = _check_payment_rows(report, payments_queryset)
    _check_payment_attempts(report, payments_queryset)

    returns_by_number = _check_sale_items_and_returns(report, sales_queryset)
    _check_refund_payment_links(report, refund_markers, returns_by_number)

    incoming_queryset = _scoped_incoming_transactions(scope)
    _check_merchant_accounts(report, scope)
    _check_incoming_transactions(report, scope)
    _emit_duplicate_payment_references(report, payments_queryset)
    _emit_duplicate_incoming_references(report, incoming_queryset)
    _check_unprocessed_webhooks(report, scope)
    return report
