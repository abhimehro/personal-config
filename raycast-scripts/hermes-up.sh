#!/bin/bash
# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Hermes Gateway Up
# @raycast.mode fullOutput
# @raycast.packageName Hermes Gateway
# @raycast.description Enable and start the Hermes gateway launchd job
# @raycast.author Abhi Mehrotra

set -euo pipefail

label="ai.hermes.gateway"
plist="$HOME/Library/LaunchAgents/$label.plist"

if [[ ! -f $plist ]]; then
	echo "No Hermes LaunchAgent plist found - run: hermes gateway install" >&2
	exit 1
fi

launchctl enable "gui/$(id -u)/$label"
if ! launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
	launchctl bootstrap "gui/$(id -u)" "$plist"
fi
launchctl kickstart -k "gui/$(id -u)/$label"
echo "Hermes gateway started ($label, launchd-managed)"
