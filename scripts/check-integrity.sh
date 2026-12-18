#!/usr/bin/env bash
# Run the shared, read-only integrity pass for this one ZenPOS installation.
set -euo pipefail
umask 077

repo_root=$(cd "$(dirname "$0")/.." && pwd)
compose_env=${ZENPOS_COMPOSE_ENV_FILE:-$repo_root/.env.production}
lock_file=${ZENPOS_INTEGRITY_LOCK_FILE:-/run/lock/zenpos/integrity.lock}
log_file=${ZENPOS_INTEGRITY_LOG_FILE:-}

if [[ ! -r $compose_env ]]; then
    echo 'ZenPOS compose environment file is missing or unreadable.' >&2
    exit 2
fi
if ! command -v flock >/dev/null 2>&1; then
    echo 'The integrity scheduler requires flock to prevent overlapping runs.' >&2
    exit 2
fi
lock_dir=$(dirname -- "$lock_file")
if ! mkdir -p -- "$lock_dir"; then
    echo 'Cannot create the configured integrity lock directory.' >&2
    exit 2
fi
if ! exec 9>"$lock_file"; then
    echo 'Cannot open the configured integrity lock file.' >&2
    exit 2
fi
chmod 600 -- "$lock_file"
if ! flock -n 9; then
    echo 'Another integrity check is already running; this scheduled run was skipped.' >&2
    exit 3
fi

cd "$repo_root"
compose=(docker compose --env-file "$compose_env")
if [[ -z $log_file ]]; then
    exec "${compose[@]}" exec -T api python manage.py check_integrity --format=json "$@"
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo 'Python 3 is required to write the configured JSONL integrity log.' >&2
    exit 2
fi
log_dir=$(dirname -- "$log_file")
if ! mkdir -p -- "$log_dir" || ! touch -- "$log_file" || ! chmod 600 -- "$log_file"; then
    echo 'Cannot create or secure the configured integrity log file.' >&2
    exit 2
fi
report_file=$(mktemp "${TMPDIR:-/tmp}/zenpos-integrity-report.XXXXXX")
diagnostic_file=$(mktemp "${TMPDIR:-/tmp}/zenpos-integrity-diagnostic.XXXXXX")
trap 'rm -f -- "$report_file" "$diagnostic_file"' EXIT

status=0
if "${compose[@]}" exec -T api python manage.py check_integrity --format=json "$@" \
    >"$report_file" 2>"$diagnostic_file"; then
    status=0
else
    status=$?
fi

# Keep the log strict JSON Lines, even when Compose or Django fails before it
# can emit a report. Expected checker output is a single JSON object on stdout;
# diagnostics and unexpected stdout are safely JSON-escaped in the private log.
status=$(python3 - "$report_file" "$diagnostic_file" "$status" "$log_file" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

report_path, diagnostic_path, status_text, log_path = sys.argv[1:]
status = int(status_text)
report_text = Path(report_path).read_text(encoding="utf-8", errors="replace")
diagnostic = Path(diagnostic_path).read_text(encoding="utf-8", errors="replace").strip()
report = None
if report_text.strip():
    try:
        parsed = json.loads(report_text)
    except json.JSONDecodeError:
        pass
    else:
        if isinstance(parsed, dict):
            report = parsed

if status in (0, 1, 3) and report is None:
    status = 2
    diagnostic = "\n".join(
        part
        for part in (diagnostic, "Integrity command did not emit a valid JSON report.")
        if part
    )

record = {
    "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    "exit_status": status,
    "report": report,
}
if diagnostic:
    record["diagnostic"] = diagnostic[:8192]
if report is None and report_text.strip():
    record["output"] = report_text.strip()[:8192]

with Path(log_path).open("a", encoding="utf-8") as logfile:
    logfile.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
print(status)
PY
)
chmod 600 -- "$log_file"

# On success the private log is the record of the run. On failure, emit the
# sanitized report and diagnostics so cron mail/monitoring can alert an operator.
if ((status != 0)); then
    emitted=0
    for output_file in "$report_file" "$diagnostic_file"; do
        if [[ -s $output_file ]]; then
            cat -- "$output_file" >&2
            emitted=1
        fi
    done
    if ((emitted == 0)); then
        printf 'Integrity command failed with exit status %s.\n' "$status" >&2
    fi
fi
exit "$status"
