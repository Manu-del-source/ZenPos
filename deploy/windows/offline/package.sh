#!/usr/bin/env bash
# Run in a clean checkout on an online Linux x86-64 build host.
set -euo pipefail
cd "$(dirname "$0")/../../.."
out=${1:?Pass a new absolute output directory outside the checkout}
[[ "$out" = /* && "$out" != "$PWD"/* && ! -e "$out" ]] || exit 2
mkdir -p "$out/App"
win=deploy/windows
cp "$win"/{.env.windows.example,install.ps1,start.ps1,stop.ps1,status.ps1,backup.ps1,nginx.windows.conf} "$out/App/"
cp "$win"/offline/{verify-restore,schedule}.ps1 "$out/App/"
cp "$win"/offline/{Install-ZenPOS.bat,setup.ps1,OFFLINE.md,prerequisites.sh} "$out/"
# Only package tracked application code, never the operator's demo or env files.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git archive HEAD apps/api frontend | tar -x -C "$tmp"
version=$(git rev-parse --short=12 HEAD)
api=zenpos-local-api:$version
web=zenpos-local-web:$version
db=zenpos-local-db:$version
docker pull --platform linux/amd64 postgres:16
docker tag postgres:16 "$db"
docker build --platform linux/amd64 -t "$api" "$tmp/apps/api"
docker build --platform linux/amd64 --build-arg VITE_LOCAL_TILL=true \
  --build-arg "VITE_PRIVACY_OPERATOR_NAME=${VITE_PRIVACY_OPERATOR_NAME:-ZenPOS Pilot}" \
  --build-arg "VITE_PRIVACY_CONTACT_EMAIL=${VITE_PRIVACY_CONTACT_EMAIL:-pilot@localhost.invalid}" \
  -t "$web" "$tmp/frontend"
python3 - "$win/docker-compose.windows.yml" "$out/App/docker-compose.windows.yml" "$api" "$web" "$db" <<'PY'
import re, sys
from pathlib import Path
src, dest, api, web, db = sys.argv[1:]
s = Path(src).read_text().replace('image: postgres:16', 'image: '+db)
for context, image, count in [('apps/api', api, 2), ('frontend', web, 1)]:
    pattern = r'(?m)^    build:\n      context: ../../'+context+r'\n(?:      .*\n)*'
    s, n = re.subn(pattern, '    image: '+image+'\n', s)
    assert n == count, 'Unexpected Compose build layout'
s = s.replace('DJANGO_DEBUG: "true"', 'DJANGO_DEBUG: "false"\n      ZENPOS_LOOPBACK_HTTP: "true"')
assert s.count('ZENPOS_LOOPBACK_HTTP') == 1
assert s.count('    image: ') == 4 and 'build:' not in s
s = s.replace('    image: ', '    pull_policy: never\n    image: ')
Path(dest).write_text(s)
PY
cd "$out"
sed -i 's/up -d --build --wait/up -d --no-build --pull never --wait/;s/up -d --wait/up -d --no-build --pull never --wait/' App/{install,start}.ps1
# Store the template under a visible name for zip tools.
mv App/.env.windows.example App/windows.env.example
docker image save -o images.tar "$api" "$web" "$db"
sha256sum images.tar App/* > SHA256SUMS
