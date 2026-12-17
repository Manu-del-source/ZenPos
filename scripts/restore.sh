#!/usr/bin/env bash
# Deliberately refuses to overwrite an existing database. Use a clean DB volume.
set -euo pipefail
if [[ $# != 2 || $2 != --confirm-empty-database ]]; then
    echo 'Usage: bash scripts/restore.sh /absolute/path/to/backup.dump --confirm-empty-database' >&2
    exit 2
fi
file=$(realpath "$1")
test -s "$file"
cd "$(dirname "$0")/.."
compose=(docker compose --env-file .env.production)
restore_stream() {
    if [[ $file == *.age ]]; then
        if [[ -z ${BACKUP_AGE_IDENTITY:-} || ! -r $BACKUP_AGE_IDENTITY ]]; then
            echo 'Set BACKUP_AGE_IDENTITY to a readable age identity file to restore this archive.' >&2
            return 2
        fi
        command -v age >/dev/null || {
            echo 'age is required to decrypt this backup.' >&2
            return 2
        }
        age --decrypt --identity "$BACKUP_AGE_IDENTITY" "$file"
    else
        cat -- "$file"
    fi
}
running=$("${compose[@]}" ps --status running --services)
if grep -Eq '^(api|web)$' <<< "$running"; then
    echo 'Stop the API and web first. Refusing to restore while application services run.' >&2
    exit 1
fi
# Any user relations (including non-public schemas) mean this is not a fresh database.
count=$("${compose[@]}" exec -T db psql -X -U zenpos -d zenpos -At -v ON_ERROR_STOP=1 \
    -c "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema' AND c.relkind IN ('r','p','v','m','S','f');")
if [[ $count != 0 ]]; then
    echo 'Refusing to overwrite a nonempty database. Restore into a new installation.' >&2
    exit 1
fi
restore_stream | "${compose[@]}" exec -T db pg_restore --list > /dev/null
restore_stream | "${compose[@]}" exec -T db pg_restore --exit-on-error --single-transaction \
    --no-owner --no-privileges -U zenpos -d zenpos
echo 'Restored. Start the application on the correct release and verify records before serving traffic.'
