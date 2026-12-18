"""Shared scope parsing, report rendering, and process-level serialization."""

import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.db import close_old_connections, connection, transaction

from modules.core.integrity import (
    INTEGRITY_LOCK_ID,
    INTEGRITY_LOCK_NAMESPACE,
    IntegrityReport,
    IntegrityScope,
    parse_integrity_scope,
    read_only_integrity_snapshot,
)

pytestmark = pytest.mark.django_db(transaction=True)


def test_scope_parser_accepts_uuid_filters_and_inclusive_local_dates():
    organization_id = uuid4()
    branch_id = uuid4()

    scope, limit = parse_integrity_scope(
        {
            "organization": str(organization_id),
            "branch": str(branch_id),
            "from_date": "2026-12-01",
            "to_date": "2026-12-17",
            "max_issues": 20,
        }
    )

    assert scope.organization_id == organization_id
    assert scope.branch_id == branch_id
    assert scope.from_date == date(2026, 12, 1)
    assert scope.to_date == date(2026, 12, 17)
    assert scope.created_from is not None
    assert scope.created_before is not None
    assert limit == 20


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"organization": "not-a-uuid"}, "must be UUIDs"),
        ({"from_date": "20261217"}, "YYYY-MM-DD"),
        ({"from_date": "2026-02-30"}, "YYYY-MM-DD"),
        ({"from_date": "2026-12-18", "to_date": "2026-12-17"}, "must not be later"),
        ({"max_issues": 0}, "between 1 and 10000"),
        ({"max_issues": 10001}, "between 1 and 10000"),
    ],
)
def test_scope_parser_rejects_unsafe_or_ambiguous_filters(options, message):
    with pytest.raises(ValueError, match=message):
        parse_integrity_scope(options)


def test_report_caps_details_but_keeps_counts_and_sanitized_identifiers():
    report = IntegrityReport(
        checker="financial_integrity",
        scope=IntegrityScope(),
        max_issues=1,
    )
    report.add_issue(
        "ERROR",
        "payment_relationship_invalid",
        record_type="payment",
        record_id=uuid4(),
        message="The linked payment has an inconsistent sale relationship.",
    )
    report.add_issue(
        "WARNING",
        "pending_mpesa_needs_review",
        record_type="payment",
        record_id=uuid4(),
        message="A payment remains pending and requires provider reconciliation.",
    )

    payload = report.as_dict()

    assert payload["status"] == "FAILED"
    assert payload["issue_counts"] == {"CRITICAL": 0, "ERROR": 1, "WARNING": 1, "INFO": 0}
    assert payload["total_issues"] == 2
    assert payload["truncated_issues"] == 1
    assert len(payload["issues"]) == 1
    assert "receipt" not in report.json().lower()
    assert "reconciliation" not in report.json().lower()


def test_read_only_snapshot_requires_standalone_postgresql_transaction():
    if connection.vendor != "postgresql":
        pytest.skip("The production checker intentionally requires PostgreSQL.")

    with transaction.atomic():
        with pytest.raises(RuntimeError, match="outside an existing database transaction"):
            with read_only_integrity_snapshot():
                pytest.fail("A nested integrity snapshot must never run.")


def test_running_checker_reports_overlap_without_waiting_or_mutating_database():
    if connection.vendor != "postgresql":
        pytest.skip("Advisory lock serialization is PostgreSQL-specific.")

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(%s, %s)",
                [INTEGRITY_LOCK_NAMESPACE, INTEGRITY_LOCK_ID],
            )

        def invoke_checker():
            close_old_connections()
            try:
                thread_output = io.StringIO()
                with pytest.raises(SystemExit) as exc:
                    call_command("check_integrity", "--format=json", stdout=thread_output)
                return exc.value.code, thread_output.getvalue()
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            exit_code, json_output = pool.submit(invoke_checker).result(timeout=20)

        assert exit_code == 3
        payload = json.loads(json_output)
        assert payload["status"] == "SKIPPED"
        assert payload["checker"] == "zenpos_integrity"
        assert "already running" in payload["reason"]
