"""Read-only restaurant split-bill allocation and settlement check."""

from django.core.management.base import BaseCommand

from modules.core.integrity_commands import add_arguments, run_integrity_command
from modules.sales.integrity import collect_split_bill_integrity


class Command(BaseCommand):
    help = (
        "Read-only check of restaurant split-bill order references, allocations, "
        "cent totals, and settlement links."
    )

    def add_arguments(self, parser):
        add_arguments(parser)

    def handle(self, *args, **options):
        run_integrity_command(
            self,
            options,
            collectors=[collect_split_bill_integrity],
            checker="split_bill_integrity",
        )
