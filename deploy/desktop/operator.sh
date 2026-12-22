#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
action=${1:-status}
exec resources/runtime/bin/python3 -I -u resources/server/runtime.py "$action" "${@:2}"
