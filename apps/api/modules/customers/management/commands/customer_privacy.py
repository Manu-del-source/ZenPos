"""Privileged, explicitly scoped customer data-request operations.

Not a public endpoint. Run only under the controller's approved case procedure.
A directory redaction is not whole-system erasure: linked business records,
historical audit entries, backups and provider copies may remain identifiable.
"""

import json
import os
from pathlib import Path
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from modules.core.audit import record_audit
from modules.core.models import AuditLog
from modules.customers.models import Customer
from modules.etims.models import EtimsInvoice
from modules.loyalty.models import LoyaltyAccount, LoyaltyLedger
from modules.payments.models import Payment, PaymentAttempt
from modules.sales.models import RestaurantOrder, Sale, SaleItem, SaleReturn

MAX_EXPORT_ROWS = 10_000


def _uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError) as exc:
        raise CommandError("Organization and case IDs must be UUIDs.") from exc


def _lookup(organization, customer_id, lock=False):
    qs = Customer.all_objects.filter(organization_id=organization, pk=customer_id)
    if lock:
        qs = qs.select_for_update()
    customer = qs.first()
    if customer is None:
        raise CommandError("Customer not found in the specified organization.")
    return customer


def _scoped_records(customer):
    """Return allowlisted rows only; inconsistencies are a manual review blocker."""
    org = customer.organization_id
    sales = Sale.objects.filter(organization_id=org, customer_id=customer.pk)
    returns = SaleReturn.objects.filter(organization_id=org, sale__in=sales).filter(
        Q(customer_id=customer.pk) | Q(customer_id__isnull=True)
    )
    accounts = LoyaltyAccount.objects.filter(organization_id=org, customer_id=customer.pk)
    ledger = LoyaltyLedger.objects.filter(
        organization_id=org, customer_id=customer.pk, account__in=accounts
    )
    # Legacy/unattributed or inconsistent relationships must not be exported
    # from another tenant, nor silently described as a complete request.
    mismatch = (
        Sale.objects.filter(customer_id=customer.pk).exclude(organization_id=org).exists()
        or SaleReturn.objects.filter(customer_id=customer.pk).exclude(pk__in=returns).exists()
        or SaleReturn.objects.filter(sale__in=sales).exclude(pk__in=returns).exists()
        or LoyaltyAccount.objects.filter(customer_id=customer.pk)
        .exclude(pk__in=accounts)
        .exists()
        or LoyaltyLedger.objects.filter(customer_id=customer.pk).exclude(pk__in=ledger).exists()
        or LoyaltyLedger.objects.filter(account__in=accounts).exclude(pk__in=ledger).exists()
        or RestaurantOrder.objects.filter(sale__in=sales).exclude(organization_id=org).exists()
    )
    if mismatch:
        raise CommandError(
            "Inconsistent or legacy linked data: stop and review tenant attribution."
        )
    payments = Payment.objects.filter(sale__in=sales)
    return sales, returns, accounts, ledger, payments


def _plan(customer, records):
    sales, returns, accounts, ledger, payments = records
    return {
        "archived": customer.is_deleted,
        "directory_redacted": customer.privacy_redacted_at is not None,
        "linked_sales": sales.count(),
        "linked_returns": returns.count(),
        "loyalty_accounts": accounts.count(),
        "loyalty_entries": ledger.count(),
        "linked_payments": payments.count(),
        "payment_attempts_for_manual_review": PaymentAttempt.objects.filter(
            payment__in=payments
        ).count(),
        "etims_invoices_for_manual_review": EtimsInvoice.objects.filter(sale__in=sales).count(),
        "restaurant_orders_for_manual_review": RestaurantOrder.objects.filter(
            sale__in=sales
        ).count(),
        "direct_customer_audit_rows_for_manual_review": AuditLog.objects.filter(
            entity_type="customer", entity_id=str(customer.pk)
        ).count(),
        "unresolved_obligations": (
            accounts.exclude(points_balance=0).exists()
            or payments.filter(status=Payment.Status.PENDING).exists()
            or returns.filter(
                status__in=[SaleReturn.Status.REQUESTED, SaleReturn.Status.AUTHORIZED]
            ).exists()
        ),
        "whole_system_erasure": False,
        "additional_review_required": True,
    }


def _limited_values(queryset, *fields):
    rows = list(queryset.order_by("pk").values(*fields)[: MAX_EXPORT_ROWS + 1])
    if len(rows) > MAX_EXPORT_ROWS:
        raise CommandError("Export limit exceeded; perform a controlled manual export instead.")
    return rows


def _export(customer, records, case_id):
    sales, returns, accounts, ledger, payments = records
    return {
        "case_id": str(case_id),
        "organization_id": str(customer.organization_id),
        "scope": "customer directory and structured linked retail records; review before release",
        "generated_at": timezone.now(),
        "customer": {
            "id": customer.pk,
            "name": customer.name,
            "phone": customer.phone,
            "created_at": customer.created_at,
            "archived_at": customer.deleted_at,
            "privacy_redacted_at": customer.privacy_redacted_at,
        },
        "sales": _limited_values(
            sales, "id", "sale_number", "created_at", "status", "total_amount",
            "tax_amount", "discount_amount", "payment_method",
        ),
        "sale_lines": _limited_values(
            SaleItem.objects.filter(sale__in=sales),
            "sale_id", "product_id", "quantity", "unit_price", "subtotal",
            "tax_amount", "quantity_returned",
        ),
        "returns": _limited_values(
            returns, "id", "sale_id", "number", "status", "reason",
            "refund_amount", "refund_method", "created_at", "completed_at",
        ),
        "loyalty_accounts": _limited_values(accounts, "id", "points_balance"),
        "loyalty_entries": _limited_values(
            ledger, "id", "account_id", "action", "points", "balance_after", "created_at",
        ),
        "payments": _limited_values(
            payments, "id", "sale_id", "method", "amount", "currency", "status", "created_at",
        ),
        # Deliberately not export raw audit snapshots, arbitrary free text,
        # staff identities, product costs, provider references/payloads,
        # credentials, other payers' details or tax transmission snapshots.
        "review": _plan(customer, records),
        "review_note": (
            "Not a complete access response. Review omitted stores, free text, "
            "historical audit/receipt and payment records, devices, backups, "
            "providers and other records before giving any copy to the requester."
        ),
    }


def _write_private_json(path, data):
    path = Path(path)
    if not path.is_absolute():
        raise CommandError("Provide an absolute output path in a secured directory.")
    fd = None
    created = False
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = None
            json.dump(data, stream, cls=DjangoJSONEncoder, indent=2)
            stream.write("\n")
    except (OSError, TypeError, ValueError) as exc:
        if fd is not None:
            os.close(fd)
        if created:
            path.unlink(missing_ok=True)
        raise CommandError("Could not safely create a new private export file.") from exc


class Command(BaseCommand):
    help = "Plan/export a verified customer request or redact an archived directory record."

    def add_arguments(self, parser):
        parser.add_argument("mode", choices=["plan", "export", "redact-directory"])
        parser.add_argument("--organization", required=True)
        parser.add_argument("--customer", type=int, required=True)
        parser.add_argument("--case-id", required=True)
        parser.add_argument("--authorized", action="store_true")
        parser.add_argument("--output")
        parser.add_argument("--confirm-target")
        parser.add_argument("--no-legal-hold", action="store_true")

    def handle(self, *args, **options):
        if not options["authorized"]:
            raise CommandError("Explicit controller authorization is required.")
        organization = _uuid(options["organization"])
        case_id = _uuid(options["case_id"])
        customer_id = options["customer"]
        mode = options["mode"]
        if mode == "redact-directory":
            if (
                options["confirm_target"] != f"{organization}:{customer_id}"
                or not options["no_legal_hold"]
            ):
                raise CommandError("Confirm the exact target and absence of any legal hold.")
            with transaction.atomic():
                customer = _lookup(organization, customer_id, lock=True)
                records = _scoped_records(customer)
                plan = _plan(customer, records)
                if not customer.is_deleted:
                    raise CommandError("Only a previously archived customer can be redacted.")
                if customer.privacy_redacted_at is not None:
                    self.stdout.write("Directory already redacted; other stores still need review.")
                    return
                if plan["unresolved_obligations"]:
                    raise CommandError(
                        "Resolve pending payments, returns or loyalty balance first."
                    )
                customer.name = "Redacted customer"
                customer.phone = ""
                customer.privacy_redacted_at = timezone.now()
                customer.save(update_fields=["name", "phone", "privacy_redacted_at"])
                record_audit(
                    action="customer.privacy_directory_redacted",
                    entity_type="customer",
                    entity_id=customer.pk,
                    after={
                        "case_id": str(case_id),
                        "organization_id": str(organization),
                        "directory_redacted": True,
                    },
                )
            self.stdout.write(
                "Directory redacted only; linked records remain for authorized review."
            )
            return

        customer = _lookup(organization, customer_id)
        records = _scoped_records(customer)
        if mode == "plan":
            self.stdout.write(json.dumps(_plan(customer, records), indent=2))
            return
        if not options["output"]:
            raise CommandError("Export requires a new private --output file.")
        if customer.privacy_redacted_at is not None:
            raise CommandError("Directory is redacted; verify residual records manually.")
        _write_private_json(options["output"], _export(customer, records, case_id))
        try:
            record_audit(
                action="customer.privacy_export_created",
                entity_type="customer",
                entity_id=customer.pk,
                after={"case_id": str(case_id), "organization_id": str(organization)},
            )
        except Exception as exc:
            # Do not leave an unrecorded export if the audit write fails.
            Path(options["output"]).unlink(missing_ok=True)
            raise CommandError("Export audit failed; the export file was removed.") from exc
        self.stdout.write("Private export created. Review and deliver securely; do not log it.")
