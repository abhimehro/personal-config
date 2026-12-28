#!/usr/bin/env bash
# Keep launchd's script path and --manual entry point. The one-shot scheduler
# uses the existing watch_config.yml, ledger and 1Password SSH agent. It does
# not run the RC watcher: that path cleans ignored overlays on branch updates.
set -euo pipefail
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
src="${BASH_SOURCE[0]}"
while [[ -L $src ]]; do
	dir="$(cd -P -- "$(dirname -- "$src")" && pwd)"
	target="$(readlink "$src")"
	[[ $target != /* ]] && target="$dir/$target"
	src="$target"
done
here="$(cd -P -- "$(dirname -- "$src")" && pwd)"
exec python3 -IB "$here/repo_maintenance_guard.py" sync "$@"
