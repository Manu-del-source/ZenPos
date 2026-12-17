#!/usr/bin/env bash
# Run from any directory. The default directory is private and gitignored.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
compose=(docker compose --env-file .env.production)
backup_dir=${BACKUP_DIR:-${1:-backups}}
retention_days=${BACKUP_RETENTION_DAYS:-14}
if [[ ! $retention_days =~ ^[1-9][0-9]*$ ]]; then
    echo 'BACKUP_RETENTION_DAYS must be a positive whole number.' >&2
    exit 2
fi
age_recipient=${BACKUP_AGE_RECIPIENT:-}
remote=${BACKUP_RCLONE_DESTINATION:-}
if [[ -n $remote && -z $age_recipient ]]; then
    echo 'Off-host upload requires BACKUP_AGE_RECIPIENT so the archive is encrypted before upload.' >&2
    exit 2
fi
mkdir -p "$backup_dir"
chmod 700 "$backup_dir"
stamp="zenpos-$(date -u +%Y%m%dT%H%M%S)-$$"
file="$backup_dir/$stamp.dump"
partial=$(mktemp "$backup_dir/.zenpos-XXXXXX")
archive_list=$(mktemp "$backup_dir/.zenpos-list-XXXXXX")
encrypted_partial=""
trap 'rm -f -- "$partial" "$archive_list"; if [[ -n ${encrypted_partial:-} ]]; then rm -f -- "$encrypted_partial"; fi' EXIT
"${compose[@]}" exec -T db pg_dump -U zenpos -d zenpos --format=custom > "$partial"
test -s "$partial"
"${compose[@]}" exec -T db pg_restore --list < "$partial" > "$archive_list"
if ! grep -Eq 'TABLE public core_auditlog([[:space:]]|$)' "$archive_list" \
    || ! grep -Eq 'TABLE DATA public core_auditlog([[:space:]]|$)' "$archive_list"; then
    echo 'Backup archive is missing the audit log table or its data entry; refusing to publish it.' >&2
    exit 1
fi
if [[ -n $age_recipient ]]; then
    command -v age >/dev/null || {
        echo 'age is required when BACKUP_AGE_RECIPIENT is configured.' >&2
        exit 2
    }
    encrypted_partial=$(mktemp "$backup_dir/.zenpos-XXXXXX.age")
    age --encrypt --recipient "$age_recipient" --output "$encrypted_partial" "$partial"
    test -s "$encrypted_partial"
    file="$backup_dir/$stamp.dump.age"
    rm -f -- "$partial"
    mv -- "$encrypted_partial" "$file"
    encrypted_partial=""
else
    mv -- "$partial" "$file"
fi
# Only remove our own complete dumps. Remote retention is set on the storage
# destination so this script never deletes an off-host copy unexpectedly.
find "$backup_dir" -maxdepth 1 -type f \
    \( -name 'zenpos-*.dump' -o -name 'zenpos-*.dump.age' \) \
    -mtime "+$retention_days" -delete
if [[ -n $remote ]]; then
    command -v rclone >/dev/null || {
        echo 'rclone is required when BACKUP_RCLONE_DESTINATION is configured.' >&2
        exit 2
    }
    rclone copyto "$file" "${remote%/}/$(basename "$file")"
fi
printf '%s\n' "$file"
