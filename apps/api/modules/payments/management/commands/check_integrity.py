"""Run all financial-integrity checks under one read-only snapshot and lock."""

from django.core.management.base import BaseCommand

from modules.core.integrity_commands import add_arguments, run_integrity_command
from modules.payments.integrity import collect_financial_integrity
from modules.sales.integrity import collect_split_bill_integrity


class Command(BaseCommand):
    help = (
        "Run the read-only financial and restaurant split-bill integrity checks "
        "as one serialized pass."
    )

    def add_arguments(self, parser):
        add_arguments(parser)

    def handle(self, *args, **options):
        run_integrity_command(
            self,
            options,
            collectors=[collect_financial_integrity, collect_split_bill_integrity],
            checker="zenpos_integrity",
        )
