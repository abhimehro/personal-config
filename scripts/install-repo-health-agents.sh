#!/usr/bin/env bash
#
# Install optional local LaunchAgents for Weekly Repository Health Reviews.
# These stubs only log readiness — they do NOT spawn Cursor agents.
# Authoritative runtime: Cursor Automations (docs/cursor-automations/weekly-repo-health.md)
#   Research: Monday 10:00 | General: Thursday 10:00
# Plists installed (local reminders only):
#   com.speedybee.repo-health.research.plist
#   com.speedybee.repo-health.general.plist

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LABELS=(
	com.speedybee.repo-health.research
	com.speedybee.repo-health.general
)

echo "=========================================="
echo "Installing Weekly Repo Health LaunchAgents"
echo "=========================================="

for label in "${LABELS[@]}"; do
	REPO_ROOT="$REPO_ROOT" bash "$REPO_ROOT/media-streaming/scripts/sync-launchagents.sh" "$label"
done

echo ""
echo "[OK] Installed. Verifying launchctl status:"
launchctl list | grep repo-health || true
echo "=========================================="
