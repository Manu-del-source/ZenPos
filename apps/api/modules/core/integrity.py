"""Shared primitives for read-only integrity reports.

Integrity checks run as a single PostgreSQL REPEATABLE READ, READ ONLY
transaction. A transaction-scoped advisory lock prevents scheduled runs from
overlapping without locking financial rows or tables. The lock is
installation-local: each self-hosted ZenPOS database has its own lock space.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from uuid import UUID

from django.apps import apps
from django.db import connection, transaction
from django.utils import timezone

SEVERITIES = ("CRITICAL", "ERROR", "WARNING", "INFO")
FAIL_SEVERITIES = frozenset({"CRITICAL", "ERROR"})

# Reserved application advisory-lock namespace. Do not reuse for business
# operations. All integrity commands share this pair so individual and bundled
# checks serialize against each other.
INTEGRITY_LOCK_NAMESPACE = 0x5A504F53
INTEGRITY_LOCK_ID = 0x494E5447


class IntegrityCheckAlreadyRunning(RuntimeError):
    """Raised when another ZenPOS integrity command holds the advisory lock."""


@dataclass(frozen=True)
class IntegrityScope:
    organization_id: UUID | None = None
    branch_id: UUID | None = None
    from_date: date | None = None
    to_date: date | None = None
    created_from: datetime | None = None
    created_before: datetime | None = None

    def as_dict(self) -> dict:
        return {
            "organization": str(self.organization_id) if self.organization_id else None,
            "branch": str(self.branch_id) if self.branch_id else None,
            "from_date": self.from_date.isoformat() if self.from_date else None,
            "to_date": self.to_date.isoformat() if self.to_date else None,
        }


def add_integrity_scope_arguments(parser) -> None:
    parser.add_argument(
        "--organization",
        help="Limit the check to this organization UUID.",
    )
    parser.add_argument(
        "--branch",
        help="Limit the check to this branch UUID (optionally within an organization).",
    )
    parser.add_argument(
        "--from-date",
        help="Include records from this local business date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--to-date",
        help="Include records through this local business date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--format",
        choices=("human", "json"),
        default="human",
        help="Report format (default: human).",
    )
    parser.add_argument(
        "--max-issues",
        type=int,
        default=1000,
        help="Maximum number of detailed findings to print (default: 1000).",
    )


def parse_integrity_scope(options: dict) -> tuple[IntegrityScope, int]:
    """Parse CLI scope without querying the database."""
    try:
        organization_id = UUID(options["organization"]) if options.get("organization") else None
        branch_id = UUID(options["branch"]) if options.get("branch") else None
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Organization and branch filters must be UUIDs.") from exc

    def parse_date(value: str | None) -> date | None:
        if value is None:
            return None
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("Date filters must use YYYY-MM-DD.")
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Date filters must use YYYY-MM-DD.") from exc

    from_date = parse_date(options.get("from_date"))
    to_date = parse_date(options.get("to_date"))

    if from_date and to_date and from_date > to_date:
        raise ValueError("--from-date must not be later than --to-date.")

    local_timezone = timezone.get_current_timezone()
    created_from = (
        timezone.make_aware(datetime.combine(from_date, time.min), local_timezone)
        if from_date
        else None
    )
    try:
        created_before = (
            timezone.make_aware(
                datetime.combine(to_date + timedelta(days=1), time.min), local_timezone
            )
            if to_date
            else None
        )
    except OverflowError as exc:
        raise ValueError("--to-date is outside the supported date range.") from exc

    max_issues = options.get("max_issues", 1000)
    if not isinstance(max_issues, int) or max_issues < 1 or max_issues > 10000:
        raise ValueError("--max-issues must be between 1 and 10000.")

    return (
        IntegrityScope(
            organization_id=organization_id,
            branch_id=branch_id,
            from_date=from_date,
            to_date=to_date,
            created_from=created_from,
            created_before=created_before,
        ),
        max_issues,
    )


def validate_integrity_scope(scope: IntegrityScope) -> None:
    """Reject unknown or mismatched organization/branch filters."""
    Organization = apps.get_model("organizations", "Organization")
    Branch = apps.get_model("branches", "Branch")

    if scope.organization_id is not None and not Organization._base_manager.filter(
        pk=scope.organization_id
    ).exists():
        raise ValueError("The requested organization does not exist.")

    if scope.branch_id is not None:
        branch = Branch._base_manager.filter(pk=scope.branch_id).values("organization_id").first()
        if branch is None:
            raise ValueError("The requested branch does not exist.")
        if (
            scope.organization_id is not None
            and branch["organization_id"] != scope.organization_id
        ):
            raise ValueError("The requested branch does not belong to that organization.")


@contextmanager
def read_only_integrity_snapshot():
    """Run one integrity pass under a consistent, non-writing DB snapshot.

    These commands are intended to run as standalone management commands, not
    inside a business transaction or a Django ``TestCase`` transaction. The
    explicit PostgreSQL setting ensures that an accidental write added to a
    future checker fails closed. No row locks are taken; only a transaction-
    scoped advisory lock serializes other integrity commands.
    """
    if connection.vendor != "postgresql":
        raise RuntimeError("Integrity checks require the PostgreSQL database backend.")
    if connection.in_atomic_block:
        raise RuntimeError(
            "Run integrity checks outside an existing database transaction."
        )

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute(
                "SELECT pg_try_advisory_xact_lock(%s, %s)",
                [INTEGRITY_LOCK_NAMESPACE, INTEGRITY_LOCK_ID],
            )
            if not cursor.fetchone()[0]:
                raise IntegrityCheckAlreadyRunning
        yield


@dataclass
class IntegrityReport:
    checker: str
    scope: IntegrityScope
    max_issues: int = 1000
    checked: dict[str, int] = field(default_factory=dict)
    issue_counts: Counter = field(default_factory=Counter)
    issues: list[dict] = field(default_factory=list)
    total_issues: int = 0
    subreports: dict[str, dict] = field(default_factory=dict)

    def increment(self, name: str, count: int = 1) -> None:
        self.checked[name] = self.checked.get(name, 0) + count

    def add_issue(
        self,
        severity: str,
        code: str,
        *,
        record_type: str,
        record_id=None,
        message: str,
    ) -> None:
        if severity not in SEVERITIES:
            raise ValueError(f"Unknown integrity severity: {severity}")
        self.total_issues += 1
        self.issue_counts[severity] += 1
        if len(self.issues) < self.max_issues:
            self.issues.append(
                {
                    "severity": severity,
                    "code": code,
                    "record_type": record_type,
                    "record_id": str(record_id) if record_id is not None else None,
                    "message": message,
                }
            )

    @property
    def has_failures(self) -> bool:
        return any(self.issue_counts[severity] for severity in FAIL_SEVERITIES)

    @property
    def truncated(self) -> int:
        return max(0, self.total_issues - len(self.issues))

    def as_dict(self) -> dict:
        result = {
            "checker": self.checker,
            "status": "FAILED" if self.has_failures else "PASSED",
            "scope": self.scope.as_dict(),
            "checked": self.checked,
            "issue_counts": {severity: self.issue_counts[severity] for severity in SEVERITIES},
            "total_issues": self.total_issues,
            "truncated_issues": self.truncated,
            "issues": self.issues,
        }
        if self.subreports:
            result["checkers"] = self.subreports
        return result

    def human(self) -> str:
        payload = self.as_dict()
        scope = payload["scope"]
        scope_parts = [f"{key}={value}" for key, value in scope.items() if value]
        lines = [
            f"{self.checker.replace('_', ' ').title()} integrity check: {payload['status']}",
            "Scope: " + (", ".join(scope_parts) if scope_parts else "all records"),
        ]
        if self.checked:
            lines.append(
                "Checked: "
                + ", ".join(f"{key}={value}" for key, value in sorted(self.checked.items()))
            )
        lines.append(
            "Findings: "
            + " | ".join(f"{severity}={self.issue_counts[severity]}" for severity in SEVERITIES)
        )
        if self.issues:
            lines.append("Details:")
            for issue in self.issues:
                identity = (
                    f" {issue['record_type']}:{issue['record_id']}" if issue["record_id"] else ""
                )
                lines.append(
                    f"  {issue['severity']} {issue['code']}{identity} — {issue['message']}"
                )
        if self.truncated:
            lines.append(f"  ... {self.truncated} additional finding(s) omitted by --max-issues.")
        return "\n".join(lines)

    def json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))


def combine_integrity_reports(
    reports: list[IntegrityReport], *, checker: str, max_issues: int
) -> IntegrityReport:
    """Combine checker reports while retaining per-checker summary counts."""
    if not reports:
        raise ValueError("At least one integrity report is required.")
    combined = IntegrityReport(checker=checker, scope=reports[0].scope, max_issues=max_issues)
    for report in reports:
        combined.subreports[report.checker] = {
            "status": "FAILED" if report.has_failures else "PASSED",
            "checked": report.checked,
            "issue_counts": {
                severity: report.issue_counts[severity] for severity in SEVERITIES
            },
            "total_issues": report.total_issues,
            "truncated_issues": report.truncated,
        }
        for name, count in report.checked.items():
            combined.increment(f"{report.checker}.{name}", count)
        combined.total_issues += report.total_issues
        combined.issue_counts.update(report.issue_counts)
        available = combined.max_issues - len(combined.issues)
        if available > 0:
            combined.issues.extend(report.issues[:available])
    return combined


def emit_integrity_report(command, report: IntegrityReport, output_format: str) -> None:
    """Write one sanitized report, then fail with status 1 for errors."""
    if output_format == "json":
        command.stdout.write(report.json())
    else:
        text = report.human()
        if report.has_failures:
            command.stderr.write(command.style.ERROR(text))
        elif report.issue_counts["WARNING"]:
            command.stdout.write(command.style.WARNING(text))
        else:
            command.stdout.write(command.style.SUCCESS(text))

    if report.has_failures:
        raise SystemExit(1)
