#!/usr/bin/env bash
set -euo pipefail

repo=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/lock" "$tmp/log"
printf 'synthetic environment\n' >"$tmp/env"

cat > "$tmp/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
case "$*" in
    *"check_integrity --format=json"*)
        if [[ ${INTEGRITY_STUB_NO_REPORT:-} == 1 ]]; then
            exit "${INTEGRITY_STUB_EXIT:-0}"
        fi
        printf '{"checker":"zenpos_integrity","status":"%s"}\n' \
            "${INTEGRITY_STUB_STATUS:-PASSED}"
        exit "${INTEGRITY_STUB_EXIT:-0}"
        ;;
    *) echo "Unexpected Docker invocation in integrity scheduler test: $*" >&2; exit 90 ;;
esac
STUB
chmod 700 "$tmp/bin/docker"
export PATH="$tmp/bin:$PATH"
cd "$repo"

log="$tmp/log/integrity.jsonl"
lock="$tmp/lock/integrity.lock"
normal_output=$(ZENPOS_COMPOSE_ENV_FILE="$tmp/env" \
    ZENPOS_INTEGRITY_LOG_FILE="$log" \
    ZENPOS_INTEGRITY_LOCK_FILE="$lock" \
    bash scripts/check-integrity.sh)
[[ -z $normal_output ]]
[[ $(stat -c '%a' "$log") == 600 ]]
[[ $(stat -c '%a' "$lock") == 600 ]]
python3 - "$log" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as logfile:
    entries = [json.loads(line) for line in logfile]
assert len(entries) == 1
assert entries[0]["exit_status"] == 0
assert entries[0]["report"]["status"] == "PASSED"
PY

failure_output="$tmp/failure.out"
if ZENPOS_COMPOSE_ENV_FILE="$tmp/env" \
    ZENPOS_INTEGRITY_LOG_FILE="$log" \
    ZENPOS_INTEGRITY_LOCK_FILE="$lock" \
    INTEGRITY_STUB_STATUS=FAILED INTEGRITY_STUB_EXIT=1 \
    bash scripts/check-integrity.sh >"$failure_output" 2>&1; then
    echo 'Integrity errors must return a nonzero status.' >&2
    exit 1
else
    status=$?
fi
[[ $status == 1 ]]
grep -q '"status":"FAILED"' "$failure_output"
python3 - "$log" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as logfile:
    entries = [json.loads(line) for line in logfile]
assert len(entries) == 2
assert entries[1]["exit_status"] == 1
assert entries[1]["report"]["status"] == "FAILED"
PY

if ZENPOS_COMPOSE_ENV_FILE="$tmp/env" \
    ZENPOS_INTEGRITY_LOG_FILE="$log" \
    ZENPOS_INTEGRITY_LOCK_FILE="$lock" \
    INTEGRITY_STUB_NO_REPORT=1 \
    bash scripts/check-integrity.sh >"$tmp/missing-report.out" 2>&1; then
    echo 'A successful command without a JSON report must fail closed.' >&2
    exit 1
else
    status=$?
fi
[[ $status == 2 ]]
python3 - "$log" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as logfile:
    entries = [json.loads(line) for line in logfile]
assert len(entries) == 3
assert entries[2]["exit_status"] == 2
assert entries[2]["report"] is None
assert "did not emit" in entries[2]["diagnostic"]
PY

exec 8>"$lock"
flock -n 8
if ZENPOS_COMPOSE_ENV_FILE="$tmp/env" \
    ZENPOS_INTEGRITY_LOG_FILE="$log" \
    ZENPOS_INTEGRITY_LOCK_FILE="$lock" \
    bash scripts/check-integrity.sh >"$tmp/overlap.out" 2>&1; then
    echo 'A second integrity run should be skipped while the lock is held.' >&2
    exit 1
else
    status=$?
fi
[[ $status == 3 ]]
grep -q 'already running' "$tmp/overlap.out"

echo 'Integrity scheduling tests passed.'
