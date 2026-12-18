"""Management-command orchestration for serialized read-only integrity checks."""

import json

from django.core.management.base import CommandError

from .integrity import (
    IntegrityCheckAlreadyRunning,
    add_integrity_scope_arguments,
    combine_integrity_reports,
    emit_integrity_report,
    parse_integrity_scope,
    read_only_integrity_snapshot,
    validate_integrity_scope,
)


def add_arguments(parser) -> None:
    add_integrity_scope_arguments(parser)


def run_integrity_command(command, options, *, collectors, checker: str) -> None:
    """Run one or more collectors under the same read-only DB snapshot."""
    output_format = options.get("format", "human")
    try:
        scope, max_issues = parse_integrity_scope(options)
    except ValueError as exc:
        raise CommandError(str(exc), returncode=2) from exc

    try:
        with read_only_integrity_snapshot():
            validate_integrity_scope(scope)
            reports = [collector(scope, max_issues=max_issues) for collector in collectors]
    except IntegrityCheckAlreadyRunning:
        if output_format == "json":
            command.stdout.write(
                json.dumps(
                    {
                        "checker": checker,
                        "status": "SKIPPED",
                        "reason": "another ZenPOS integrity check is already running",
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            raise SystemExit(3) from None
        raise CommandError(
            "Another ZenPOS integrity check is already running; this check was skipped.",
            returncode=3,
        ) from None
    except ValueError as exc:
        raise CommandError(str(exc), returncode=2) from exc
    except RuntimeError as exc:
        raise CommandError(str(exc), returncode=2) from exc

    if len(reports) == 1:
        report = reports[0]
    else:
        report = combine_integrity_reports(
            reports,
            checker=checker,
            max_issues=max_issues,
        )
    emit_integrity_report(command, report, output_format)
