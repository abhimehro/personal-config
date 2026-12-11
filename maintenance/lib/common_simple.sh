#!/usr/bin/env bash
# Simplified and robust common.sh library for maintenance scripts

set -euo pipefail

# Architecture and OS detection
ARCH="$(uname -m)"
OS_VER="$(sw_vers -productVersion)"

# Simple PATH setup for Apple Silicon
export PATH="$PATH:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# Repository-aware paths
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC2034 # Public path for callers of this library.
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MNT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Logging setup
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
mkdir -p "$LOG_DIR" "$MNT_ROOT/tmp"

# shellcheck source=maintenance/lib/config.sh
source "$SCRIPT_DIR/config.sh" || return 1
set -a
maintenance_load_config "$MNT_ROOT/conf/config.env" || {
	set +a
	return 1
}
set +a

# =============================================================================
# LOGGING FUNCTIONS
# =============================================================================

log() {
	local level="${1:-INFO}"
	shift
	local ts
	ts="$(date '+%Y-%m-%d %H:%M:%S')"
	local script_name
	script_name="$(basename "${BASH_SOURCE[2]:-${BASH_SOURCE[1]:-common}}" .sh)"
	local line="$ts [$level] [$script_name] $*"

	echo "$line" | tee -a "$LOG_DIR/${script_name}.log" 2>/dev/null || echo "$line"
}

log_debug() {
	if [[ ${DEBUG:-0} == "1" ]]; then
		# NOTE: Debug logging is intentionally non-fatal; ignore log failures.
		log "DEBUG" "$@" || true
	fi
}
log_info() { log "INFO" "$@"; }
log_warn() { log "WARNING" "$@"; }
log_error() { log "ERROR" "$@"; }

# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

# Simple locking using mkdir
with_lock() {
	local name
	name="${1:-$(basename "${BASH_SOURCE[1]}" .sh)}"
	local lock_dir="$MNT_ROOT/tmp/${name}.lock"

	if mkdir "$lock_dir" 2>/dev/null; then
		# Defer expansion until EXIT; never interpolate the path into trap code.
		_MAINTENANCE_LOCK_DIR="$lock_dir"
		trap 'rmdir -- "$_MAINTENANCE_LOCK_DIR" 2>/dev/null || true' EXIT
		trap 'exit 130' INT
		trap 'exit 143' TERM
		log_debug "Lock acquired: $lock_dir"
	else
		log_warn "Another instance is running (lock: $lock_dir); exiting."
		exit 0
	fi
}

# Get disk usage percentage
percent_used() {
	local path="${1:-/}"
	df -P "$path" | awk 'NR==2 {print $5}' | tr -d '%'
}

# Check if auto-remediation is enabled
should_auto_remediate() {
	[[ ${HEALTHCHECK_AUTO_REMEDIATE:-0} == "1" ]]
}

# Simple notification
notify() {
	local title="${1:-Maintenance}"
	local message="${2:-Completed}"

	# macOS notification
	if command -v osascript >/dev/null 2>&1; then
		osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' -- "$message" "$title" 2>/dev/null || true
	fi
}

# Prune old log files
prune_logs() {
	local days="${LOG_RETENTION_DAYS:-60}"
	if [[ -d $LOG_DIR ]]; then
		find "$LOG_DIR" -type f -name "*.log" -mtime +"$days" -delete 2>/dev/null || true
	fi
}

# Retry function
retry() {
	local max_attempts="${1:-3}"
	local delay="${2:-5}"
	shift 2
	local cmd=("${@}")
	local attempt=1

	until "${cmd[@]}"; do
		local rc=$?
		if [[ $attempt -ge $max_attempts ]]; then
			log_error "Command failed after $max_attempts attempts: ${cmd[*]}"
			return $rc
		fi

		log_warn "Attempt $attempt/$max_attempts failed; retrying in ${delay}s"
		sleep "$delay"
		((attempt++))
	done
}

# Legacy compatibility
require_cmd() {
	local cmd="$1"
	if ! command -v "$cmd" >/dev/null 2>&1; then
		log_error "Missing required command: $cmd"
		return 1
	fi
}

script_basename() {
	basename "${BASH_SOURCE[1]:-${BASH_SOURCE[0]}}" .sh
}

acquire_lock() { with_lock "$@"; }

# Log successful load
log_debug "Common library loaded - Arch: $ARCH, macOS: $OS_VER"
