"""Check movement chains from their first recorded before-balance baseline.

Some legacy branch balances were seeded from ``Product.stock_level`` before a
movement existed, so the first movement's ``quantity_before`` is the available
opening baseline. Branch balances with no movements are left untouched.
"""

from itertools import groupby

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F, Q

from modules.inventory.models import BranchStock, InventoryMovement


class Command(BaseCommand):
    help = "Check branch stock balances against their append-only inventory movements."

    def handle(self, *args, **options):
        issues = []
        balances = {
            (row["branch_id"], row["product_id"]): row["quantity"]
            for row in BranchStock.objects.values("branch_id", "product_id", "quantity").iterator(
                chunk_size=2000
            )
        }

        mismatched_scope = BranchStock.objects.filter(
            ~Q(organization_id=F("branch__organization_id"))
            | ~Q(organization_id=F("product__organization_id"))
        ).values_list("pk", "branch_id", "organization_id")
        for stock_id, branch_id, organization_id in mismatched_scope.iterator(chunk_size=2000):
            issues.append(
                f"Branch stock {stock_id} has organization {organization_id}, "
                f"which does not match its branch/product organization scope "
                f"(branch {branch_id})."
            )

        movements = (
            InventoryMovement.objects.filter(branch__isnull=False)
            .order_by("branch_id", "product_id", "created_at", "pk")
            .values_list(
                "branch_id",
                "product_id",
                "organization_id",
                "branch__organization_id",
                "product__organization_id",
                "quantity",
                "quantity_before",
                "quantity_after",
                "pk",
            )
            .iterator(chunk_size=2000)
        )

        checked = 0
        for key, rows in groupby(movements, key=lambda row: (row[0], row[1])):
            expected_before = None
            for (
                branch_id,
                product_id,
                organization_id,
                branch_organization_id,
                product_organization_id,
                quantity,
                quantity_before,
                quantity_after,
                movement_id,
            ) in rows:
                checked += 1
                if (
                    organization_id != branch_organization_id
                    or organization_id != product_organization_id
                ):
                    issues.append(
                        f"Movement {movement_id} crosses organization scope "
                        f"(movement={organization_id}, branch={branch_organization_id}, "
                        f"product={product_organization_id})."
                    )
                if quantity_after != quantity_before + quantity:
                    issues.append(
                        f"Movement {movement_id} has an invalid before/delta/after equation."
                    )
                if expected_before is not None and quantity_before != expected_before:
                    issues.append(
                        f"Inventory ledger gap for branch {branch_id}, product {product_id} "
                        f"at movement {movement_id}."
                    )
                expected_before = quantity_after

            stock_quantity = balances.get(key)
            if stock_quantity is None:
                issues.append(
                    f"Inventory movements exist for branch {key[0]}, product {key[1]} "
                    "without a branch stock balance."
                )
            elif expected_before != stock_quantity:
                issues.append(
                    f"Branch stock drift for branch {key[0]}, product {key[1]}: "
                    f"ledger={expected_before}, balance={stock_quantity}."
                )

        for issue in issues[:20]:
            self.stderr.write(self.style.ERROR(issue))
        if issues:
            remaining = len(issues) - 20
            suffix = f" ({remaining} more not shown)" if remaining > 0 else ""
            raise CommandError(f"Inventory integrity check found {len(issues)} issue(s){suffix}.")

        self.stdout.write(
            self.style.SUCCESS(
                f"Inventory integrity check passed: {len(balances)} branch stock balance(s), "
                f"{checked} movement(s) checked."
            )
        )
