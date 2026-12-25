#!/usr/bin/env bash
# Scheduled upgrades are proposals only. Never prune the shared cache, move
# branches, stage changes or commit what's already in someone else's index.
set -euo pipefail
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
here="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -IB "$here/repo_maintenance_guard.py" trunk "$@"
