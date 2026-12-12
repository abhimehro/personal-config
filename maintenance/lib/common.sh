#!/usr/bin/env bash
# Working maintenance common library

set -euo pipefail

# Architecture and OS detection
ARCH="$(uname -m)"
OS_VER="$(sw_vers -productVersion 2>/dev/null || echo "unknown")"

# Simple PATH setup for Apple Silicon
export PATH="$PATH:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# Repository-aware paths
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MNT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# Logging setup
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
if [[ ${1-} != --defer-log-init ]]; then
	mkdir -p "$LOG_DIR" "$MNT_ROOT/tmp"
fi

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

	# Optimize date call using printf (Bash 4.2+)
	local ts
	if ((BASH_VERSINFO[0] > 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] >= 2))); then
		printf -v ts '%(%Y-%m-%d %H:%M:%S)T' -1
	else
		ts="$(date '+%Y-%m-%d %H:%M:%S')"
	fi

	# Optimize basename using parameter expansion
	local source_path="${BASH_SOURCE[2]:-${BASH_SOURCE[1]:-common}}"
	local script_name="${source_path##*/}"
	script_name="${script_name%.sh}"

	local line="$ts [$level] [$script_name] $*"

	echo "$line" | tee -a "$LOG_DIR/${script_name}.log" 2>/dev/null || echo "$line"
}

log_debug() { [[ ${DEBUG:-0} == "1" ]] && log "DEBUG" "$@" || true; }
log_info() { log "INFO" "$@"; }
log_warn() { log "WARNING" "$@"; }
log_error() { log "ERROR" "$@"; }

# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

# Simple locking using mkdir
with_lock() {
	local name="${1:-$(basename "${BASH_SOURCE[1]}" .sh)}"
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
	# Optimize: Combine awk and tr, avoid extra pipe and process
	df -P "$path" | awk 'NR==2 {sub(/%/, "", $5); print $5}'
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

# Ensure the maintenance log directory exists and is writable.
# launchd jobs run without a login shell; a missing directory silently
# discards all output, which makes scheduled runs unauditable.
ensure_log_dir() {
	local dir="${1:-${LOG_DIR:-$HOME/Library/Logs/maintenance}}"
	if [[ ! -d $dir ]]; then
		mkdir -p "$dir" 2>/dev/null || {
			printf 'ERROR: cannot create log directory: %s\n' "$dir" >&2
			return 1
		}
	fi
	if [[ ! -w $dir ]]; then
		printf 'ERROR: log directory is not writable: %s\n' "$dir" >&2
		return 1
	fi
	return 0
}

# Prune old log files
prune_logs() {
	local days="${LOG_RETENTION_DAYS:-60}"
	if [[ -d $LOG_DIR ]]; then
		# Cover .err and .out as well as .log. launchd writes stderr/stdout to .err/.out,
		# and those were previously never pruned, so a single noisy job could grow
		# unbounded (googledrive_backup_full.err reached 6.6 MB in one week).
		#
		# Skip files a writer still holds open: unlinking them would send later writes
		# to an unlinked inode and would not reclaim space until the writer closed it.
		local old_log
		while IFS= read -r old_log; do
			[[ -n $old_log ]] || continue
			# Without lsof we cannot tell whether a writer still holds the file, so
			# only prune .log (which launchd does not write to directly) and leave
			# .err/.out alone rather than risk unlinking an open file.
			if ! command -v lsof >/dev/null 2>&1; then
				case "$old_log" in
				*.err | *.out) continue ;;
				esac
			elif lsof -- "$old_log" >/dev/null 2>&1; then
				continue
			fi
			rm -f "$old_log" 2>/dev/null || true
		done < <(find "$LOG_DIR" -type f \( -name "*.log" -o -name "*.err" -o -name "*.out" \) \
			-mtime +"$days" 2>/dev/null)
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

# Legacy compatibility functions
require_cmd() {
	local cmd="$1"
	if ! command -v "$cmd" >/dev/null 2>&1; then
		log_error "Missing required command: $cmd"
		return 1
	fi
}

script_basename() {
	local source_path="${BASH_SOURCE[1]:-${BASH_SOURCE[0]}}"
	local name="${source_path##*/}"
	echo "${name%.sh}"
}

acquire_lock() { with_lock "$@"; }

log_file_init() {
	local base="${1:-$(script_basename)}"
	LOG_FILE="$LOG_DIR/${base}-$(date +%Y%m%d).log"
	touch "$LOG_FILE" || true
}

with_retry() {
	local attempts="$1"
	shift
	local delay="$1"
	shift
	retry "$attempts" "$delay" "$@"
}

after_success() {
	local hook="$REPO_ROOT/.cursor/scripts/backup-configs.sh"
	if [[ -x $hook ]]; then
		"$hook" --reason "$(basename "$0")" 2>/dev/null || true
	fi
}

cleanup_and_exit() {
	local exit_code="${1:-0}"
	prune_logs
	exit "$exit_code"
}

# Log successful load
log_debug "Common library loaded - Arch: $ARCH, macOS: $OS_VER" || true
