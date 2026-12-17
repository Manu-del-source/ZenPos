"""Read-only cross-ledger check for sales, payments, refunds, and M-Pesa."""

from django.core.management.base import BaseCommand

from modules.core.integrity_commands import add_arguments, run_integrity_command
from modules.payments.integrity import collect_financial_integrity


class Command(BaseCommand):
    help = (
        "Read-only financial integrity check for sale totals, payment allocations, "
        "refunds, and M-Pesa records."
    )

    def add_arguments(self, parser):
        add_arguments(parser)

    def handle(self, *args, **options):
        run_integrity_command(
            self,
            options,
            collectors=[collect_financial_integrity],
            checker="financial_integrity",
        )
