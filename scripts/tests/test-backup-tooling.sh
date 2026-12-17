#!/usr/bin/env bash
set -euo pipefail

repo=$(cd "$(dirname "$0")/../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/local" "$tmp/encrypted" "$tmp/remote"
export BACKUP_TEST_RESTORED="$tmp/restored.dump"

cat > "$tmp/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
case " $* " in
    *" pg_dump "*) printf 'synthetic postgres archive\n' ;;
    *" pg_restore --list "*) cat >/dev/null ;;
    *" pg_restore --exit-on-error "*) cat >"$BACKUP_TEST_RESTORED" ;;
    *" psql "*) printf '0\n' ;;
    *" ps --status running --services "*) ;;
    *) echo "Unexpected docker invocation in backup test: $*" >&2; exit 90 ;;
esac
STUB

cat > "$tmp/bin/age" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} == --encrypt ]]; then
    output=""
    input=""
    while (($#)); do
        case "$1" in
            --output) output=$2; shift 2 ;;
            --recipient) shift 2 ;;
            *) input=$1; shift ;;
        esac
    done
    cp -- "$input" "$output"
else
    input="${@: -1}"
    cat -- "$input"
fi
STUB

cat > "$tmp/bin/rclone" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
[[ $1 == copyto ]]
if [[ ${BACKUP_TEST_RCLONE_FAIL:-} == 1 ]]; then
    exit 3
fi
cp -- "$2" "$BACKUP_TEST_REMOTE_UPLOAD"
STUB

chmod 700 "$tmp/bin/"*
export PATH="$tmp/bin:$PATH"
cd "$repo"

if BACKUP_RETENTION_DAYS=0 bash scripts/backup.sh "$tmp/local" >/dev/null 2>&1; then
    echo 'Invalid retention should fail.' >&2
    exit 1
fi
if BACKUP_RCLONE_DESTINATION=fake:backups bash scripts/backup.sh "$tmp/local" >/dev/null 2>&1; then
    echo 'Off-host upload without encryption should fail.' >&2
    exit 1
fi

touch "$tmp/local/zenpos-old.dump"
touch -d '3 days ago' "$tmp/local/zenpos-old.dump"
plain=$(BACKUP_RETENTION_DAYS=1 bash scripts/backup.sh "$tmp/local")
[[ -s $plain && $plain == *.dump ]]
[[ ! -e $tmp/local/zenpos-old.dump ]]

export BACKUP_TEST_REMOTE_UPLOAD="$tmp/remote/uploaded.dump.age"
encrypted=$(BACKUP_RETENTION_DAYS=30 BACKUP_AGE_RECIPIENT=age1synthetic \
    BACKUP_RCLONE_DESTINATION=fake:zenpos \
    bash scripts/backup.sh "$tmp/encrypted")
[[ -s $encrypted && $encrypted == *.dump.age ]]
[[ ! -e ${encrypted%.age} ]]
cmp -s "$encrypted" "$BACKUP_TEST_REMOTE_UPLOAD"

mkdir "$tmp/upload-failure"
if BACKUP_AGE_RECIPIENT=age1synthetic BACKUP_RCLONE_DESTINATION=fake:zenpos \
    BACKUP_TEST_RCLONE_FAIL=1 bash scripts/backup.sh "$tmp/upload-failure" >/dev/null 2>&1; then
    echo 'Failed off-host upload should fail the backup job.' >&2
    exit 1
fi
compgen -G "$tmp/upload-failure/zenpos-*.dump.age" >/dev/null

printf 'synthetic identity\n' > "$tmp/age-identity"
BACKUP_AGE_IDENTITY="$tmp/age-identity" \
    bash scripts/restore.sh "$encrypted" --confirm-empty-database >/dev/null
cmp -s "$encrypted" "$BACKUP_TEST_RESTORED"

BACKUP_TEST_RESTORED="$tmp/restored-plain.dump" \
    bash scripts/restore.sh "$plain" --confirm-empty-database >/dev/null
cmp -s "$plain" "$tmp/restored-plain.dump"
echo 'Backup tooling tests passed.'
