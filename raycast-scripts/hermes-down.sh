#!/bin/bash
# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Hermes Gateway Down
# @raycast.mode fullOutput
# @raycast.packageName Hermes Gateway
# @raycast.description Stop and disable the Hermes gateway launchd job until Hermes Gateway Up
# @raycast.author Abhi Mehrotra

set -euo pipefail

label="ai.hermes.gateway"
plist="$HOME/Library/LaunchAgents/$label.plist"

if [[ -f $plist ]]; then
	launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
	launchctl disable "gui/$(id -u)/$label"
fi

# Sweep orphans: the gateway can be launched outside launchd (e.g. hermes gateway run)
pkill -f "hermes gateway run" 2>/dev/null || true
echo "Hermes gateway stopped and disabled (survives login until Hermes Gateway Up)"
