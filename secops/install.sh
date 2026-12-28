#!/usr/bin/env bash
# ==============================================================================
# SecOps Autopilot — installer / loader
# ==============================================================================
# Renders the three LaunchAgents into ~/Library/LaunchAgents and (re)loads
# them via the shared sync-launchagents installer.
# Idempotent: safe to run repeatedly. Run from anywhere.
#
#   bash ~/secops/install.sh            # install + load
#   bash ~/secops/install.sh --uninstall  # bootout + remove plists
# ==============================================================================
set -Eeuo pipefail

REPO_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && cd .. && pwd -P)"
export REPO_ROOT
LA_DIR="$HOME/Library/LaunchAgents"
LABELS=(com.speedybee.secops.phase1 com.speedybee.secops.phase2 com.speedybee.secops.phase3)
UID_NUM="$(id -u)"

uninstall() {
	for label in "${LABELS[@]}"; do
		launchctl bootout "gui/$UID_NUM/$label" 2>/dev/null || true
		rm -f "$LA_DIR/$label.plist"
		echo "removed $label"
	done
	echo "SecOps Autopilot uninstalled."
}

install() {
	local label failed=0
	for label in "${LABELS[@]}"; do
		if ! bash "$REPO_ROOT/media-streaming/scripts/sync-launchagents.sh" "$label"; then
			echo "Failed to install $label" >&2
			failed=1
		fi
	done
	echo
	echo "Current status:"
	launchctl list | grep secops || true
	return "$failed"
}

case "${1-}" in
--uninstall) uninstall ;;
*) install ;;
esac
