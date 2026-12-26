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

# For cleanup jobs with no positional arguments. Parse before config or logging
# so invalid invocations cannot start a live job and CLI preview wins over env.
destructive_parse_preview_args() {
	local arg
	for arg in "$@"; do
		case "$arg" in
		--dry-run | -n) DRY_RUN=1 ;;
		--help | -h)
			printf 'Usage: %s [--dry-run|-n]\n' "${0##*/}"
			exit 0
			;;
		*)
			printf 'Error: unknown argument: %q\n' "$arg" >&2
			exit 2
			;;
		esac
	done
}

destructive_setup_logging() {
	DELETION_LOG_FILE=""
	if destructive_is_live; then
		mkdir -p "${1%/*}" || return 1
		DELETION_LOG_FILE="$1"
	fi
}

destructive_message() {
	if [[ -n ${DELETION_LOG_FILE:-} ]]; then
		printf '%s\n' "$1" | tee -a "$DELETION_LOG_FILE"
	else
		printf '%s\n' "$1"
	fi
}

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

# %q makes a path with spaces or control characters safe to log on one line.
destructive_audit() {
	local event="$1" path="$2"
	if [[ -n ${DELETION_LOG_FILE:-} && ${DRY_RUN:-0} == 0 ]]; then
		printf '[DELETE] %s: %q\n' "$event" "$path" >>"$DELETION_LOG_FILE" && return 0
	fi
	printf '[DELETE] %s: %q\n' "$event" "$path" >&2
}

destructive_remove() {
	local mode="$1" path="$2"
	[[ -e $path || -L $path ]] || return 0
	if destructive_is_dry_run; then
		destructive_audit 'Would remove' "$path"
	elif rm "$mode" -- "$path" 2>/dev/null; then
		destructive_audit 'Removed' "$path"
	else
		destructive_audit 'Failed to remove' "$path"
		return 1
	fi
}

destructive_rm_rf() {
	local path failed=0
	for path in "$@"; do
		destructive_remove -rf "$path" || failed=1
	done
	return "$failed"
}

# Consume an existing NUL-delimited selection from find/fd.
destructive_remove_paths() {
	local path failed=0
	while IFS= read -r -d '' path; do
		if destructive_remove "$1" "$path"; then
			printf '1\n'
		else
			failed=1
		fi
	done
	return "$failed"
}

# Callers provide only find paths/predicates (no actions). Emit one line per
# candidate/removal for counts; keep audit messages out of that stream.
destructive_find_delete() {
	local path find_action=()
	if destructive_is_dry_run; then
		find_action=(-depth -print0)
	else
		# GNU find only prints after a successful -delete; BSD always
		# evaluates it as true. Emit the path in both cases on either OS.
		find_action=(\( -delete -print0 -o -print0 \))
	fi
	if ! find "$@" "${find_action[@]}" 2>/dev/null | while IFS= read -r -d '' path; do
		if [[ $DRY_RUN == 1 ]]; then
			destructive_audit 'Would remove' "$path"
		elif [[ -e $path || -L $path ]]; then
			destructive_audit 'Failed to remove' "$path"
			continue
		else
			destructive_audit 'Removed' "$path"
		fi
		printf '1\n'
	done; then
		destructive_audit 'Incomplete scan or deletion under' "$1"
	fi
}

# Only a successful scan with no matches permits removal. Invert the root's
# age test so descendants at the cutoff are protected too.
destructive_tree_is_stale() (
	set -o pipefail
	# Stop reading at the first match without a GNU-only find action.
	if find "$1" -mindepth 1 ! -mtime "+$2" -print0 2>/dev/null | while IFS= read -r -d '' _; do
		exit 1
	done; then
		return 0
	# A match may cause SIGPIPE in find. Warn only if no match was read.
	elif ((PIPESTATUS[1] == 0)); then
		destructive_audit 'Incomplete scan under' "$1"
	fi
	return 1
)
