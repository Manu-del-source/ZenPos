"""PostgreSQL audit-table triggers protect existing rows without blocking inserts."""

import pytest
from django.db import DatabaseError, transaction
from django.db.models.deletion import ProtectedError

from modules.core.audit import record_audit
from modules.core.models import AuditLog

pytestmark = pytest.mark.django_db(transaction=True)


def _database_rejection(operation):
    with pytest.raises(DatabaseError):
        # A savepoint clears PostgreSQL's failed-transaction state after the
        # expected trigger exception so the rest of the test can inspect rows.
        with transaction.atomic():
            operation()


def test_audit_rows_can_be_created_normally(manager, branch):
    row = record_audit(
        action="sale.created",
        entity_type="sale",
        entity_id="sale-id",
        actor=manager,
        branch=branch,
        after={"total_amount": "10.00"},
    )

    assert AuditLog.objects.get(pk=row.pk).after == {"total_amount": "10.00"}


def test_audit_inserts_roll_back_with_the_business_transaction(manager):
    with pytest.raises(RuntimeError, match="rollback sentinel"):
        with transaction.atomic():
            record_audit(
                action="sale.created",
                entity_type="sale",
                entity_id="rolled-back-sale",
                actor=manager,
            )
            raise RuntimeError("rollback sentinel")

    assert not AuditLog.objects.filter(entity_id="rolled-back-sale").exists()


def test_database_rejects_audit_updates(manager):
    row = record_audit(action="sale.created", entity_type="sale", actor=manager)

    _database_rejection(
        lambda: AuditLog.objects.filter(pk=row.pk).update(action="tampered")
    )

    row.refresh_from_db()
    assert row.action == "sale.created"


def test_database_rejects_audit_deletions(manager):
    row = record_audit(action="sale.created", entity_type="sale", actor=manager)

    _database_rejection(lambda: AuditLog.objects.filter(pk=row.pk).delete())

    assert AuditLog.objects.filter(pk=row.pk).exists()



def test_database_rejects_audit_truncate(manager):
    from django.db import connection

    row = record_audit(action="sale.created", entity_type="sale", actor=manager)

    def truncate():
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE TABLE core_auditlog")

    _database_rejection(truncate)
    assert AuditLog.objects.filter(pk=row.pk).exists()


def test_referenced_users_and_branches_cannot_be_deleted(manager, branch):
    record_audit(
        action="branch.created",
        entity_type="branch",
        entity_id=branch.pk,
        actor=manager,
        branch=branch,
    )

    with pytest.raises(ProtectedError):
        manager.delete()
    with pytest.raises(ProtectedError):
        branch.delete()

    assert AuditLog.objects.filter(actor=manager, branch=branch).exists()
