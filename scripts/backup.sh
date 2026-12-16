#!/usr/bin/env bash
# Run from any directory. The default directory is private and gitignored.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
compose=(docker compose --env-file .env.production)
backup_dir=${1:-backups}
mkdir -p "$backup_dir"
chmod 700 "$backup_dir"
file="$backup_dir/zenpos-$(date -u +%Y%m%dT%H%M%S)-$$.dump"
partial=$(mktemp "$backup_dir/.zenpos-XXXXXX")
trap 'rm -f -- "$partial"' EXIT
"${compose[@]}" exec -T db pg_dump -U zenpos -d zenpos --format=custom > "$partial"
test -s "$partial"
"${compose[@]}" exec -T db pg_restore --list < "$partial" > /dev/null
mv -- "$partial" "$file"
# Only remove our own complete dumps; off-host retention must be configured separately.
find "$backup_dir" -maxdepth 1 -type f -name 'zenpos-*.dump' -mtime +14 -delete
printf '%s\n' "$file"
