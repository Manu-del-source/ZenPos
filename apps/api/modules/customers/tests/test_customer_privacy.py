"""Synthetic tests only: scope, private export and guarded directory redaction."""

import json
import stat
from decimal import Decimal
from io import StringIO
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction

from modules.core.models import AuditLog
from modules.customers.models import Customer
from modules.loyalty.models import LoyaltyAccount
from modules.payments.models import Payment
from modules.sales.models import Sale

pytestmark = pytest.mark.django_db


def run_request(mode, customer, **kwargs):
    options = {
        "organization": str(customer.organization_id),
        "customer": customer.pk,
        "case_id": str(uuid4()),
        "authorized": True,
        "stdout": StringIO(),
    }
    options.update(kwargs)
    call_command("customer_privacy", mode, **options)
    return options["stdout"].getvalue()


def make_sale(customer, cashier, organization=None):
    return Sale.objects.create(
        organization=organization or customer.organization,
        cashier=cashier,
        customer=customer,
        sale_number=str(uuid4()),
        total_amount=Decimal("100.00"),
        tax_amount=Decimal("0.00"),
        payment_method=Sale.PaymentMethod.CASH,
    )


def test_scoped_plan_has_no_identifiers(customer, other_organization):
    output = run_request("plan", customer)
    plan = json.loads(output)
    assert plan["linked_sales"] == 0
    assert plan["whole_system_erasure"] is False
    assert customer.name not in output
    assert customer.phone not in output
    with pytest.raises(CommandError, match="not found"):
        run_request("plan", customer, organization=str(other_organization.pk))
    with pytest.raises(CommandError, match="authorization"):
        run_request("plan", customer, authorized=False)


def test_export_is_private_and_isolated(customer, make_user, other_organization, tmp_path):
    cashier = make_user("privacy-cashier")
    sale = make_sale(customer, cashier)
    rival = Customer.objects.create(
        organization=other_organization, name="Foreign Person", phone=customer.phone
    )
    target = tmp_path / "case.json"
    output = run_request("export", customer, output=str(target))
    data = json.loads(target.read_text())
    assert data["customer"]["name"] == customer.name
    assert data["customer"]["phone"] == customer.phone
    assert [item["id"] for item in data["sales"]] == [str(sale.pk)]
    assert "Foreign Person" not in target.read_text()
    assert rival.name not in output
    assert customer.phone not in output
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert AuditLog.objects.filter(
        action="customer.privacy_export_created", entity_id=str(customer.pk)
    ).count() == 1
    with pytest.raises(CommandError, match="private export"):
        run_request("export", customer, output=str(target))
    assert json.loads(target.read_text()) == data


def test_cross_tenant_relationship_fails_closed(
    customer, make_user, other_organization, tmp_path
):
    cashier = make_user("privacy-cashier")
    make_sale(customer, cashier, organization=other_organization)
    target = tmp_path / "must-not-exist.json"
    with pytest.raises(CommandError, match="tenant attribution"):
        run_request("export", customer, output=str(target))
    assert not target.exists()


def approved_options(customer):
    return {
        "confirm_target": f"{customer.organization_id}:{customer.pk}",
        "no_legal_hold": True,
    }


def test_redaction_requires_archive_and_exact_confirmation(customer):
    with pytest.raises(CommandError, match="exact target"):
        run_request("redact-directory", customer)
    with pytest.raises(CommandError, match="previously archived"):
        run_request("redact-directory", customer, **approved_options(customer))
    assert Customer.objects.filter(pk=customer.pk, phone=customer.phone).exists()


def test_redaction_refuses_unresolved_payment_and_loyalty(customer, make_user):
    cashier = make_user("privacy-cashier")
    sale = make_sale(customer, cashier)
    payment = Payment.objects.create(
        sale=sale, method=Payment.Method.MPESA, amount=Decimal("100"), status=Payment.Status.PENDING
    )
    customer.soft_delete()
    with pytest.raises(CommandError, match="pending payments"):
        run_request("redact-directory", customer, **approved_options(customer))
    payment.status = Payment.Status.COMPLETED
    payment.save(update_fields=["status"])
    LoyaltyAccount.objects.create(
        customer=customer, organization=customer.organization, points_balance=1
    )
    with pytest.raises(CommandError, match="loyalty balance"):
        run_request("redact-directory", customer, **approved_options(customer))


def test_directory_redaction_preserves_sale_and_never_logs_phone(
    customer, make_user, other_organization
):
    cashier = make_user("privacy-cashier")
    sale = make_sale(customer, cashier)
    rival = Customer.objects.create(
        organization=other_organization, name="Foreign Person", phone=customer.phone
    )
    original_phone, original_name = customer.phone, customer.name
    customer.soft_delete()
    output = run_request("redact-directory", customer, **approved_options(customer))
    assert original_phone not in output
    assert original_name not in output
    customer.refresh_from_db()
    assert customer.name == "Redacted customer"
    assert customer.phone == ""
    assert customer.privacy_redacted_at is not None
    sale.refresh_from_db()
    assert sale.customer_id == customer.id
    assert str(sale.total_amount) == "100.00"
    rival.refresh_from_db()
    assert rival.phone == original_phone
    event = AuditLog.objects.get(
        action="customer.privacy_directory_redacted", entity_id=str(customer.pk)
    )
    assert event.before is None
    assert original_phone not in json.dumps(event.after)
    assert original_name not in json.dumps(event.after)
    with pytest.raises(ValidationError, match="cannot be restored"):
        customer.restore()
    with pytest.raises(IntegrityError), transaction.atomic():
        Customer.all_objects.filter(pk=customer.pk).update(deleted_at=None)
    run_request("redact-directory", customer, **approved_options(customer))
    assert AuditLog.objects.filter(
        action="customer.privacy_directory_redacted", entity_id=str(customer.pk)
    ).count() == 1


def test_redaction_rolls_back_if_audit_fails(customer, monkeypatch):
    from modules.customers.management.commands import customer_privacy

    customer.soft_delete()
    original_phone, original_name = customer.phone, customer.name

    def fail_audit(**kwargs):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(customer_privacy, "record_audit", fail_audit)
    with pytest.raises(RuntimeError, match="synthetic"):
        run_request("redact-directory", customer, **approved_options(customer))
    customer.refresh_from_db()
    assert customer.privacy_redacted_at is None
    assert customer.phone == original_phone
    assert customer.name == original_name
