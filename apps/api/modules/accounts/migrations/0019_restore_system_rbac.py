"""Restore platform RBAC seed data after a deliberate tenant-data reset.

The original seed migrations have already been recorded as applied in existing
installations. This migration replays them idempotently so system roles and
permissions exist even when application tables were intentionally emptied.
"""

import importlib

from django.db import migrations


SEED_STEPS = (
    ("0003_seed_rbac", "seed_rbac"),
    ("0004_branches_view_permission", "grant_branch_view"),
    ("0005_audit_view_permission", "grant_audit_view"),
    ("0006_purchases_view_permission", "grant_purchases_view"),
    ("0007_purchases_approve_permission", "grant_purchases_approve"),
    ("0008_purchases_receive_permission", "grant_purchases_receive"),
    ("0009_returns_request_permission", "grant"),
    ("0011_till_cash_permissions", "grant_till_cash_permissions"),
    ("0012_expense_permissions", "grant_expense_permissions"),
    ("0014_seed_hr_manager", "seed_hr_manager"),
    ("0015_hr_pos_access", "grant_hr_pos_access"),
    ("0016_accountant_inventory_read_access", "grant_accountant_inventory_read_access"),
)


def restore_seed_data(apps, schema_editor):
    for migration_name, function_name in SEED_STEPS:
        module = importlib.import_module(
            f"modules.accounts.migrations.{migration_name}"
        )
        getattr(module, function_name)(apps, schema_editor)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0018_remove_clerk_user_identity"),
        ("organizations", "0003_remove_clerk_organization_identity"),
    ]

    operations = [
        migrations.RunPython(restore_seed_data, migrations.RunPython.noop),
    ]
