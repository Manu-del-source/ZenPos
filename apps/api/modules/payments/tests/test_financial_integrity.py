"""Read-only financial integrity checker: totals, allocations, refunds, and receipts."""

import io
import json
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import DatabaseError
from django.utils import timezone

from modules.core.integrity import read_only_integrity_snapshot
from modules.core.models import AuditLog
from modules.payments.models import (
    IncomingTillTransaction,
    MerchantTillAccount,
    Payment,
    PaymentAttempt,
)
from modules.sales.models import Sale, SaleItem, SaleReturn, SaleReturnLine

pytestmark = pytest.mark.django_db(transaction=True)


def make_sale(cashier, product, *, number, total="100.00", method=Sale.PaymentMethod.CASH):
    amount = Decimal(total)
    sale = Sale.objects.create(
        cashier=cashier,
        organization_id=cashier.organization_id,
        branch=cashier.branch_access.first().branch,
        sale_number=number,
        total_amount=amount,
        tax_amount=Decimal("0.00"),
        discount_amount=Decimal("0.00"),
        payment_method=method,
    )
    item = SaleItem.objects.create(
        sale=sale,
        product=product,
        quantity=Decimal("1.000"),
        unit_price=amount,
        unit_cost=Decimal("0.00"),
        subtotal=amount,
        tax_amount=Decimal("0.00"),
    )
    return sale, item


def run_json(command="check_financial_integrity", *arguments, expect_failure=False):
    output = io.StringIO()
    if expect_failure:
        with pytest.raises(SystemExit) as exc:
            call_command(command, *arguments, "--format=json", stdout=output)
        assert exc.value.code == 1
    else:
        call_command(command, *arguments, "--format=json", stdout=output)
    return json.loads(output.getvalue())


def test_consistent_cash_sale_passes_without_writes(cashier, product):
    sale, _item = make_sale(cashier, product, number="FIN-OK")
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.CASH,
        amount=sale.total_amount,
        status=Payment.Status.COMPLETED,
    )
    before_audit_count = AuditLog.objects.count()

    report = run_json()

    assert report["status"] == "PASSED"
    assert report["issue_counts"] == {"CRITICAL": 0, "ERROR": 0, "WARNING": 0, "INFO": 0}
    assert report["checked"]["sales"] == 1
    assert AuditLog.objects.count() == before_audit_count


def test_overpayment_duplicate_receipt_and_redaction_are_reported(cashier, product):
    first, _ = make_sale(cashier, product, number="FIN-OVER-1", method=Sale.PaymentMethod.MPESA)
    second, _ = make_sale(cashier, product, number="FIN-OVER-2", method=Sale.PaymentMethod.MPESA)
    secret_receipt = "PRIVATE-RECEIPT-9087"
    Payment.objects.create(
        sale=first,
        method=Payment.Method.MPESA,
        amount=Decimal("125.00"),
        status=Payment.Status.COMPLETED,
        provider_reference=secret_receipt,
    )
    Payment.objects.create(
        sale=second,
        method=Payment.Method.MPESA,
        amount=Decimal("100.00"),
        status=Payment.Status.COMPLETED,
        provider_reference=secret_receipt.lower(),
    )

    output = io.StringIO()
    with pytest.raises(SystemExit) as exc:
        call_command("check_financial_integrity", "--format=json", stdout=output)

    report = json.loads(output.getvalue())
    codes = {issue["code"] for issue in report["issues"]}
    assert exc.value.code == 1
    assert report["status"] == "FAILED"
    assert "sale_overpaid" in codes
    assert "duplicate_mpesa_provider_reference" in codes
    assert "completed_mpesa_missing_evidence" in codes
    assert secret_receipt not in output.getvalue()
    assert "customer" not in output.getvalue().lower()


def test_sale_item_total_mismatch_and_wrong_payment_method_are_detected(cashier, product):
    sale, _item = make_sale(cashier, product, number="FIN-TOTAL")
    Sale.objects.filter(pk=sale.pk).update(total_amount=Decimal("110.00"))
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.MPESA,
        amount=Decimal("100.00"),
        status=Payment.Status.COMPLETED,
        provider_reference="QK71HLN2X9",
    )

    report = run_json(expect_failure=True)
    codes = {issue["code"] for issue in report["issues"]}

    assert "sale_total_mismatch" in codes
    assert "cash_sale_outstanding_balance" in codes
    assert "payment_method_sale_mismatch" in codes


def test_refund_above_paid_amount_and_inconsistent_return_lines_are_detected(
    cashier, product
):
    sale, item = make_sale(cashier, product, number="FIN-REFUND")
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.CASH,
        amount=sale.total_amount,
        status=Payment.Status.COMPLETED,
    )
    returned_at = timezone.now()
    ret = SaleReturn.objects.create(
        organization_id=sale.organization_id,
        branch_id=sale.branch_id,
        sale=sale,
        number="RET-FIN-OVER",
        status=SaleReturn.Status.COMPLETED,
        reason=SaleReturn.Reason.OTHER,
        refund_method=SaleReturn.RefundMethod.CASH,
        refund_amount=Decimal("150.00"),
        requested_by=cashier,
        authorized_by=cashier,
        authorized_at=returned_at,
        completed_by=cashier,
        completed_at=returned_at,
    )
    SaleReturnLine.objects.create(
        sale_return=ret,
        sale_item=item,
        product=product,
        original_quantity=Decimal("1.000"),
        already_returned=Decimal("0.000"),
        quantity=Decimal("1.000"),
        unit_price=Decimal("100.00"),
        line_amount=Decimal("150.00"),
    )
    SaleItem.objects.filter(pk=item.pk).update(quantity_returned=Decimal("1.000"))

    report = run_json(expect_failure=True)
    codes = {issue["code"] for issue in report["issues"]}

    assert "sale_refunds_exceed_refundable_amount" in codes
    assert "return_line_amount_mismatch" in codes



def test_completed_mpesa_refund_without_provider_evidence_is_warning(cashier, product):
    sale, item = make_sale(
        cashier, product, number="FIN-MPESA-REFUND", method=Sale.PaymentMethod.MPESA
    )
    original_payment = Payment.objects.create(
        sale=sale,
        method=Payment.Method.MPESA,
        amount=sale.total_amount,
        status=Payment.Status.COMPLETED,
        provider_reference="QK71HLN2X9",
    )
    PaymentAttempt.objects.create(
        payment=original_payment,
        attempt_number=1,
        provider="MPESA",
        checkout_request_id="ws_CO_FIN_MPESA_REFUND",
        request_payload={},
        response_payload={},
        provider_amount=sale.total_amount,
        status=Payment.Status.COMPLETED,
    )
    returned_at = timezone.now()
    ret = SaleReturn.objects.create(
        organization_id=sale.organization_id,
        branch_id=sale.branch_id,
        sale=sale,
        number="RET-FIN-MPESA",
        status=SaleReturn.Status.COMPLETED,
        reason=SaleReturn.Reason.OTHER,
        refund_method=SaleReturn.RefundMethod.MPESA,
        refund_amount=sale.total_amount,
        requested_by=cashier,
        authorized_by=cashier,
        authorized_at=returned_at,
        completed_by=cashier,
        completed_at=returned_at,
    )
    SaleReturnLine.objects.create(
        sale_return=ret,
        sale_item=item,
        product=product,
        original_quantity=Decimal("1.000"),
        already_returned=Decimal("0.000"),
        quantity=Decimal("1.000"),
        unit_price=sale.total_amount,
        line_amount=sale.total_amount,
    )
    SaleItem.objects.filter(pk=item.pk).update(quantity_returned=Decimal("1.000"))
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.MPESA,
        amount=sale.total_amount,
        status=Payment.Status.REFUNDED,
        provider_reference="refund:RET-FIN-MPESA",
    )

    report = run_json()
    issues = [
        issue for issue in report["issues"]
        if issue["code"] == "completed_mpesa_refund_requires_provider_verification"
    ]

    assert report["status"] == "PASSED"
    assert len(issues) == 1
    assert issues[0]["severity"] == "WARNING"


def test_matched_incoming_mpesa_must_match_sale_payment_relationship(
    cashier, product, organization, branch
):
    sale, _item = make_sale(cashier, product, number="FIN-C2B", method=Sale.PaymentMethod.MPESA)
    account = MerchantTillAccount.objects.create(
        organization=organization,
        branch=branch,
        shortcode="600999",
        environment=MerchantTillAccount.Environment.SANDBOX,
    )
    payment = Payment.objects.create(
        sale=sale,
        method=Payment.Method.MPESA,
        amount=sale.total_amount,
        status=Payment.Status.COMPLETED,
        provider_reference="QK71HLN2X9",
        received_by=cashier,
    )
    IncomingTillTransaction.objects.create(
        account=account,
        receipt_number="QK71HLN2X9",
        amount=sale.total_amount,
        currency="KES",
        transaction_time=timezone.now(),
        status=IncomingTillTransaction.Status.MATCHED,
        matched_sale=sale,
        matched_payment=payment,
        matched_by=cashier,
        matched_at=timezone.now(),
    )

    assert run_json()["status"] == "PASSED"

    IncomingTillTransaction.objects.filter(matched_payment=payment).update(matched_sale_id=None)
    report = run_json(expect_failure=True)
    codes = {issue["code"] for issue in report["issues"]}
    assert "matched_incoming_transaction_incomplete" in codes
    assert "incoming_transaction_payment_mismatch" in codes


def test_read_only_snapshot_rejects_a_write():
    with pytest.raises(DatabaseError):
        with read_only_integrity_snapshot():
            AuditLog.objects.create(action="must-not-write", entity_type="test")


def test_organization_filter_scopes_the_report(cashier, product, other_organization):
    sale, _ = make_sale(cashier, product, number="FIN-SCOPE")
    Payment.objects.create(
        sale=sale,
        method=Payment.Method.CASH,
        amount=sale.total_amount,
        status=Payment.Status.COMPLETED,
    )

    report = run_json("check_financial_integrity", "--organization", str(other_organization.pk))

    assert report["status"] == "PASSED"
    assert report["checked"].get("sales", 0) == 0
