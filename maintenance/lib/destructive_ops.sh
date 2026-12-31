#!/usr/bin/env bash
# Shared dry-run / destructive-op helpers for maintenance scripts.
# This file is sourced, not executed directly.
#
# Pattern (match deep_cleaner / health_check):
#   destructive_capture_dry_run_override
#   # source ../conf/config.env
#   destructive_restore_dry_run_override
#
# Then gate deletes with destructive_is_dry_run / destructive_rm_rf /
# destructive_find_delete.

# Capture DRY_RUN before config.env may reset it to 0.
destructive_capture_dry_run_override() {
	__DESTRUCTIVE_DRY_RUN_OVERRIDE="${DRY_RUN-}"
}

# Normalize DRY_RUN to 0|1. Known truthy → 1; known falsey → 0; anything else
# exits the script (never fall through to live deletes on ambiguous values).
destructive_normalize_dry_run() {
	case "${DRY_RUN:-0}" in
	"" | 0 | false | FALSE | no | NO | off | OFF)
		DRY_RUN=0
		;;
	1 | true | TRUE | yes | YES | on | ON)
		DRY_RUN=1
		;;
	*)
		# SECURITY: fail closed — refuse to run when the gate is ambiguous.
		printf '%s\n' "error: DRY_RUN must be 0/1 (or true/false/yes/no/on/off); got '${DRY_RUN}'" >&2
		exit 1
		;;
	esac
}

# Restore a pre-config DRY_RUN value when the caller exported one.
destructive_restore_dry_run_override() {
	# NOTE: empty means unset before source; do not treat as an override.
	if [[ -n ${__DESTRUCTIVE_DRY_RUN_OVERRIDE-} ]]; then
		DRY_RUN="$__DESTRUCTIVE_DRY_RUN_OVERRIDE"
	fi
	DRY_RUN="${DRY_RUN:-0}"
	destructive_normalize_dry_run
}

destructive_is_dry_run() {
	# SECURITY: normalize first so DRY_RUN=true/yes never silently means live.
	# After normalize, only DRY_RUN=0 is live; 1 is preview; ambiguous already exited.
	destructive_normalize_dry_run
	[[ ${DRY_RUN} == "1" ]]
}

# True only when cleanup may mutate. Inverse of destructive_is_dry_run.
destructive_is_live() {
	destructive_normalize_dry_run
	[[ ${DRY_RUN} == "0" ]]
}

# Log a skipped mutation. Optional message args are appended after the prefix.
destructive_dry_run_log() {
	local msg="${*-}"
	if [[ -n $msg ]]; then
		printf '%s\n' "[DRY RUN] $msg"
	else
		printf '%s\n' "[DRY RUN] skipping destructive action"
	fi
}

# Remove paths unless DRY_RUN=1. Returns 0 even if a path is missing.
destructive_rm_rf() {
	if destructive_is_dry_run; then
		destructive_dry_run_log "Would remove: $*"
		return 0
	fi
	rm -rf "$@"
}

# Run find with either -print (dry-run) or -print -delete (live).
# All arguments are forwarded to find before the action predicate.
# Prints matching paths to stdout (same as find -print) so callers can count.
destructive_find_delete() {
	if destructive_is_dry_run; then
		# SECURITY: dry-run must never delete; print matches for preview/count only.
		find "$@" -print 2>/dev/null || true
	else
		find "$@" -print -delete 2>/dev/null || true
	fi
}
