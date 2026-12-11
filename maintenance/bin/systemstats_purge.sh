#!/usr/bin/env bash
#
# systemstats_purge.sh
#
# Purpose:
#   Reduce CPU pressure from macOS `systemstats` (the com.apple.systemstats.*
#   daemons that feed power/energy analytics). We cannot disable or remove the
#   daemon itself -- it lives in /System/Library/LaunchDaemons and is protected
#   by SIP. Instead this script:
#     1. Purges accumulated *.stats history in /private/var/db/systemstats,
#        which shrinks the dataset the daily "analysis" job has to churn through.
#     2. Optionally kicks the currently running instance so a fresh, idle one
#        is spawned on the next scheduled interval.
#
#   App Tamer's AutoSlow handles the live CPU throttling (see
#   maintenance/conf/apptamer_autoslow.applescript); this script is purely
#   about keeping the on-disk history small so the analysis pass stays cheap.
#
# Requirements:
#   - Needs root to touch /private/var/db/systemstats. When run without sudo it
#     logs a warning and exits 0 (so it never breaks an automated chain).
#
# Idempotent:
#   Safe to run repeatedly. A missing glob (nothing to delete) is treated as
#   success, not an error -- mirrors the harmless fish "No matches" message you
#   saw when re-running the manual rm.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$SCRIPT_DIR/../lib/destructive_ops.sh"
destructive_parse_preview_args "$@"
destructive_capture_dry_run_override
# shellcheck source=maintenance/lib/config.sh
source "$SCRIPT_DIR/../lib/config.sh"
maintenance_load_config "$SCRIPT_DIR/../conf/config.env"
destructive_restore_dry_run_override

STATS_DIR="/private/var/db/systemstats"
if [[ ! -d $STATS_DIR ]]; then
	printf 'Stats directory not found; nothing to purge: %s\n' "$STATS_DIR"
	exit 0
fi
if destructive_is_dry_run; then
	destructive_find_delete "$STATS_DIR" -maxdepth 1 -type f -name '*.stats' >/dev/null
	if [[ ${SYSTEMSTATS_KICK_DAEMON:-0} == 1 ]]; then
		destructive_dry_run_log "Would restart systemstats after purging"
	fi
	exit 0
fi

# Do not request elevation from a scheduled job.
if ((EUID != 0)); then
	printf 'Not running as root; skipping systemstats purge.\n' >&2
	exit 0
fi

# shellcheck source=maintenance/lib/common.sh
source "$SCRIPT_DIR/../lib/common.sh"
destructive_restore_dry_run_override
with_lock "systemstats_purge"
destructive_setup_logging "$LOG_DIR/systemstats_purge.log"
log_info "systemstats purge started"

PURGED=$(destructive_find_delete "$STATS_DIR" -maxdepth 1 -type f -name '*.stats' | wc -l | tr -d ' ')
log_info "Removed $PURGED stats file(s)"

if [[ ${SYSTEMSTATS_KICK_DAEMON:-0} == 1 ]] && destructive_is_live; then
	if killall systemstats 2>/dev/null; then
		log_info "Sent SIGTERM to running systemstats (will relaunch on next interval)"
	else
		log_info "No running systemstats instance to kick"
	fi
fi

notify "systemstats Purge" "Removed ${PURGED} stats file(s)"
log_info "systemstats purge complete"
