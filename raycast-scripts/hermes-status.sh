#!/bin/bash
# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Hermes Gateway Status
# @raycast.mode fullOutput
# @raycast.packageName Hermes Gateway
# @raycast.description Show launchd state, PIDs, and listening ports of the Hermes gateway
# @raycast.author Abhi Mehrotra

set -euo pipefail

label="ai.hermes.gateway"
uid="$(id -u)"

if launchctl print "gui/$uid/$label" >/dev/null 2>&1; then
	# No matching keys is a normal unloaded-looking print, not a failed status check.
	launchctl print "gui/$uid/$label" | grep -E '^	(state|pid|runs) =' || true
else
	echo "launchd: not loaded (booted out or disabled)"
fi

# The listener lives on a grandchild process, so walk the launchd job's whole tree
pids=()
if launchctl print "gui/$uid/$label" >/dev/null 2>&1; then
	# The job can unload between the check above and this read. An empty pid
	# means "not running"; it must not abort the rest of the status output.
	root="$(launchctl print "gui/$uid/$label" 2>/dev/null | sed -nE 's/^	pid = ([0-9]+)$/\1/p')" || root=""
	if [[ -n $root ]]; then
		pids+=("$root")
		while read -r child; do
			[[ -n $child ]] || continue
			pids+=("$child")
			while read -r grandchild; do
				[[ -n $grandchild ]] && pids+=("$grandchild")
			done < <(pgrep -P "$child")
		done < <(pgrep -P "$root")
	fi
fi

if [[ -n ${pids[0]:-} ]]; then
	joined="$(
		IFS=,
		echo "${pids[*]}"
	)"
	echo "gateway: PID ${joined//,/,	}" | tr '\t' ' '
	echo "listening on:"
	lsof -nP -a -p "$joined" -iTCP -sTCP:LISTEN 2>/dev/null | awk '/LISTEN/ {print "  " $9}' | sort -u || true
else
	echo "process: not running"
fi
