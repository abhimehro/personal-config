#!/usr/bin/env bash

# Prefer caller/test HOME; default only when unset (Linux CI must not mkdir /Users).
export HOME="${HOME:-/Users/speedybee}"

# Self-contained system cleanup script - DAILY VERSION
#
# SAFETY: --dry-run or DRY_RUN=1 overrides config.env. Preview deletes without
# removing files. Live deletes are expected under launchd; there is no trash
# recovery for aged caches/Downloads — restore from Time Machine / backups.
# See docs/destructive-automation-safety.md.
set -euo pipefail

# Configuration
LOG_DIR="$HOME/Library/Logs/maintenance"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$SCRIPT_DIR/../lib/destructive_ops.sh" || exit 1
destructive_parse_preview_args "$@"
# Preserve environment DRY_RUN override before config.env may reset it.
destructive_capture_dry_run_override

# Load config
# shellcheck source=maintenance/lib/config.sh
source "$SCRIPT_DIR/../lib/config.sh" || exit 1
maintenance_load_config "$SCRIPT_DIR/../conf/config.env" || exit 1

destructive_restore_dry_run_override
destructive_setup_logging "$LOG_DIR/system_cleanup.log" || exit 1

# Skip on Mondays if automated, unless forced (e.g., called from the monthly matrix).
if destructive_is_live && [[ ${FORCE_RUN:-0} != "1" ]] && [[ ${AUTOMATED_RUN:-0} == "1" ]] && [[ "$(date +%u)" -eq 1 ]]; then
	echo "$(date '+%Y-%m-%d %H:%M:%S') [INFO] [system_cleanup] Skipping execution on Monday (Weekly Maintenance handles cleanup today)." | tee -a "$LOG_DIR/system_cleanup.log"
	exit 0
fi

# Basic logging
if [[ ${BASH_VERSINFO[0]} -ge 4 ]]; then
	get_timestamp() {
		# SECURITY: Prevent Command Injection (CWE-78) by validating dynamic variable name
		if [[ ! $1 =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ ]]; then
			echo "Error: Invalid variable name '$1'" >&2
			return 1
		fi
		printf -v "$1" "%(%Y-%m-%d %H:%M:%S)T" -1
	}
else
	get_timestamp() {
		# POSIX-compliant fallback to avoid eval security theater
		date '+%Y-%m-%d %H:%M:%S'
	}
fi

log_info() {
	local ts
	if [[ ${BASH_VERSINFO[0]} -ge 4 ]]; then
		get_timestamp ts
	else
		ts="$(get_timestamp)"
	fi
	destructive_message "$ts [INFO] [system_cleanup] $*"
}

log_warn() {
	local ts
	if [[ ${BASH_VERSINFO[0]} -ge 4 ]]; then
		get_timestamp ts
	else
		ts="$(get_timestamp)"
	fi
	destructive_message "$ts [WARNING] [system_cleanup] $*"
}

if destructive_is_dry_run; then
	log_info "DRY_RUN=1 — preview only; no files will be deleted"
fi

# NOTE: maintenance/conf/config.env may use inline comments inside double-quoted
# values (e.g. CLEANUP_CACHE_DAYS="30      # ..."). Those strings break find -mtime,
# brew --prune, etc. Extract a leading integer for any variable used numerically.
_int_from_config() {
	local raw="${1-}"
	local default="${2-30}"
	if [[ $raw =~ ^[[:space:]]*([0-9]+) ]]; then
		printf '%s\n' "${BASH_REMATCH[1]}"
	else
		printf '%s\n' "$default"
	fi
}

CLEANUP_CACHE_DAYS="$(_int_from_config "${CLEANUP_CACHE_DAYS-}" 30)"
TMP_CLEAN_DAYS="$(_int_from_config "${TMP_CLEAN_DAYS-}" 7)"
XCODE_DERIVEDDATA_KEEP_DAYS="$(_int_from_config "${XCODE_DERIVEDDATA_KEEP_DAYS-}" 30)"
BREW_CLEAN_PRUNE_DAYS="$(_int_from_config "${BREW_CLEAN_PRUNE_DAYS-}" 30)"
LOG_RETENTION_DAYS="$(_int_from_config "${LOG_RETENTION_DAYS-}" 60)"
DIAGNOSTIC_RETENTION_DAYS="$(_int_from_config "${DIAGNOSTIC_RETENTION_DAYS-}" 30)"

# Get disk usage percentage
percent_used() {
	local path="${1:-/}"
	df -P "$path" | awk 'NR==2 {print $5}' | tr -d '%'
}

log_info "System cleanup started"

DISK_BEFORE=$(percent_used "/")
log_info "Disk usage before cleanup: ${DISK_BEFORE}%"

CLEANED_ITEMS=0

# 1) Prune user caches older than CLEANUP_CACHE_DAYS
CACHE_DIR="${HOME}/Library/Caches"
if [[ -d ${CACHE_DIR} ]]; then
	log_info "Pruning caches older than ${CLEANUP_CACHE_DAYS:-30} days in ${CACHE_DIR}"

	# Clean cache files (excluding critical system caches)
	for cache_subdir in "${CACHE_DIR}"/*; do
		if [[ -d $cache_subdir ]]; then
			# ⚡ Bolt Optimization: parameter expansion avoids process spawning
			subdir_name="${cache_subdir##*/}"
			case "$subdir_name" in
			# Skip critical system caches and editor caches handled by editor_cleanup.sh
			com.apple.* | CloudKit | CrashReporter | SkyLight | Cursor | dev.zed.Zed | com.microsoft.VSCode) continue ;;
			*)
				FILES_CLEANED=$(destructive_find_delete "$cache_subdir" -type f -mtime +"${CLEANUP_CACHE_DAYS:-30}" | wc -l | tr -d ' ')
				if [[ $FILES_CLEANED -gt 0 ]]; then
					if destructive_is_dry_run; then
						log_info "[DRY RUN] Would clean $FILES_CLEANED cache files from $subdir_name"
					else
						log_info "Cleaned $FILES_CLEANED cache files from $subdir_name"
					fi
					CLEANED_ITEMS=$((CLEANED_ITEMS + FILES_CLEANED))
				fi
				;;
			esac
		fi
	done

	# Live cleanup can also remove directories emptied by file pruning above.
	destructive_find_delete "$CACHE_DIR" -mindepth 1 -type d -empty >/dev/null
fi

# 2) Clean TMPDIR and /tmp files older than TMP_CLEAN_DAYS
TEMP_ROOTS=("/tmp")
configured_temp="${TMPDIR:-/tmp}"
if [[ $configured_temp != "/tmp" && -d $configured_temp && ! -L ${configured_temp%/} ]] &&
	configured_tmp=$(cd -- "$configured_temp" && pwd -P) &&
	system_tmp=$(cd "/tmp" && pwd -P); then
	case "$configured_tmp/" in
	"$system_tmp/"*)
		# macOS /tmp can be a symlink that find would not descend into.
		[[ ! -L "/tmp" ]] || TEMP_ROOTS=("$configured_tmp")
		;;
	*)
		case "$system_tmp/" in
		"$configured_tmp/"*) TEMP_ROOTS=("$configured_tmp") ;;
		*) TEMP_ROOTS+=("$configured_tmp") ;;
		esac
		;;
	esac
fi
for TDIR in "${TEMP_ROOTS[@]}"; do
	if [[ -d $TDIR ]]; then
		log_info "Cleaning temporary files older than ${TMP_CLEAN_DAYS:-7} days in $TDIR"
		# launchd does not set USER; derive it so `set -u` cannot abort here.
		TEMP_FILES_CLEANED=$(destructive_find_delete "$TDIR" -type f -mtime +"${TMP_CLEAN_DAYS:-7}" -user "${USER:-$(id -un)}" | wc -l | tr -d ' ')
		if [[ $TEMP_FILES_CLEANED -gt 0 ]]; then
			if destructive_is_dry_run; then
				log_info "[DRY RUN] Would clean $TEMP_FILES_CLEANED temporary files from $TDIR"
			else
				log_info "Cleaned $TEMP_FILES_CLEANED temporary files from $TDIR"
			fi
			CLEANED_ITEMS=$((CLEANED_ITEMS + TEMP_FILES_CLEANED))
		fi
	fi
done

# 3) Xcode DerivedData cleanup (if present)
DDIR="${HOME}/Library/Developer/Xcode/DerivedData"
if [[ -d ${DDIR} ]]; then
	log_info "Pruning Xcode DerivedData older than ${XCODE_DERIVEDDATA_KEEP_DAYS:-30} days"
	XCODE_CLEANED=$(
		{ find "$DDIR" -mindepth 1 -maxdepth 1 -mtime +"${XCODE_DERIVEDDATA_KEEP_DAYS}" -print0 2>/dev/null ||
			log_warn "Could not scan all Xcode DerivedData" >&2; } |
			while IFS= read -r -d '' candidate; do
				if [[ -d $candidate && ! -L $candidate ]] &&
					! destructive_tree_is_stale "$candidate" "$XCODE_DERIVEDDATA_KEEP_DAYS"; then
					continue
				fi
				printf '%s\0' "$candidate"
			done |
			{ destructive_remove_paths -rf || log_warn "Could not remove all stale DerivedData" >&2; } |
			wc -l | tr -d ' '
	)
	if [[ $XCODE_CLEANED -gt 0 ]]; then
		if destructive_is_dry_run; then
			log_info "[DRY RUN] Would clean $XCODE_CLEANED Xcode DerivedData directories"
		else
			log_info "Cleaned $XCODE_CLEANED Xcode DerivedData directories"
		fi
		CLEANED_ITEMS=$((CLEANED_ITEMS + XCODE_CLEANED))
	fi
fi

# 4) iOS Simulator cleanup (if present)
IOS_SIM_DIR="${HOME}/Library/Developer/CoreSimulator/Caches/dyld"
if [[ -d ${IOS_SIM_DIR} ]]; then
	log_info "Cleaning iOS Simulator caches"
	IOS_FILES_CLEANED=$(destructive_find_delete "${IOS_SIM_DIR}" -type f -mtime +7 | wc -l | tr -d ' ')
	if [[ $IOS_FILES_CLEANED -gt 0 ]]; then
		if destructive_is_dry_run; then
			log_info "[DRY RUN] Would clean $IOS_FILES_CLEANED iOS Simulator cache files"
		else
			log_info "Cleaned $IOS_FILES_CLEANED iOS Simulator cache files"
		fi
		CLEANED_ITEMS=$((CLEANED_ITEMS + IOS_FILES_CLEANED))
	fi
fi

# 5) Homebrew cleanup
if command -v brew >/dev/null 2>&1; then
	if destructive_is_dry_run; then
		log_info "[DRY RUN] Would run Homebrew cleanup --prune=${BREW_CLEAN_PRUNE_DAYS:-30} and autoremove"
	else
		log_info "Running Homebrew cleanup"
		if brew cleanup --prune="${BREW_CLEAN_PRUNE_DAYS:-30}" 2>&1 | tee -a "$LOG_DIR/system_cleanup.log"; then
			log_info "Homebrew cleanup completed successfully"
			CLEANED_ITEMS=$((CLEANED_ITEMS + 1))
		fi

		if brew autoremove 2>&1 | tee -a "$LOG_DIR/system_cleanup.log"; then
			log_info "Homebrew autoremove completed successfully"
		fi
	fi
fi

# 6) Language/tool caches (safe cleanup)
# SECURITY: `npm cache verify` garbage-collects unneeded cache content — treat
# it like pip/gem and skip under DRY_RUN so preview truly preserves caches.
if command -v npm >/dev/null 2>&1; then
	if destructive_is_dry_run; then
		log_info "[DRY RUN] Would verify npm cache (verify also GCs unused entries)"
	else
		log_info "Verifying npm cache"
		if npm cache verify 2>&1 | tee -a "$LOG_DIR/system_cleanup.log"; then
			log_info "npm cache verified successfully"
		fi
	fi
fi

if command -v pip3 >/dev/null 2>&1; then
	if destructive_is_dry_run; then
		log_info "[DRY RUN] Would purge pip cache"
	else
		log_info "Purging pip cache"
		if pip3 cache purge 2>&1 | tee -a "$LOG_DIR/system_cleanup.log"; then
			log_info "pip cache purged successfully"
			CLEANED_ITEMS=$((CLEANED_ITEMS + 1))
		fi
	fi
fi

if command -v gem >/dev/null 2>&1; then
	if destructive_is_dry_run; then
		log_info "[DRY RUN] Would run gem cleanup"
	else
		log_info "Cleaning gem cache"
		if gem cleanup 2>&1 | tee -a "$LOG_DIR/system_cleanup.log"; then
			log_info "gem cleanup completed successfully"
			CLEANED_ITEMS=$((CLEANED_ITEMS + 1))
		fi
	fi
fi

# 7) macOS system cleanup
log_info "Cleaning system logs and temporary files"

# Clean user logs older than 30 days
USER_LOGS_DIR="${HOME}/Library/Logs"
if [[ -d ${USER_LOGS_DIR} ]]; then
	LOG_FILES_CLEANED=$(destructive_find_delete "${USER_LOGS_DIR}" -type f -name "*.log" -mtime +30 | wc -l | tr -d ' ')
	if [[ $LOG_FILES_CLEANED -gt 0 ]]; then
		if destructive_is_dry_run; then
			log_info "[DRY RUN] Would clean $LOG_FILES_CLEANED old log files"
		else
			log_info "Cleaned $LOG_FILES_CLEANED old log files"
		fi
		CLEANED_ITEMS=$((CLEANED_ITEMS + LOG_FILES_CLEANED))
	fi
fi

# Clean crash reports and diagnostic logs older than DIAGNOSTIC_RETENTION_DAYS.
# These are .ips/.diag/.crash files, not *.log, so the sweep above never
# matched them. ~/Library/Logs is whitelisted in mole and ignored by
# CleanMyMac, so this is the only thing that bounds DiagnosticReports growth.
# The directory itself is preserved; only stale files inside it are removed.
DIAGNOSTIC_DIRS=(
	"${USER_LOGS_DIR}/DiagnosticReports"
	"${USER_LOGS_DIR}/CrashReporter"
)
for diag_dir in "${DIAGNOSTIC_DIRS[@]}"; do
	[[ -d $diag_dir ]] || continue
	DIAG_FILES_CLEANED=$(destructive_find_delete "$diag_dir" -type f \
		\( -name "*.ips" -o -name "*.diag" -o -name "*.crash" -o -name "*.spin" -o -name "*.hang" \) \
		-mtime +"${DIAGNOSTIC_RETENTION_DAYS}" | wc -l | tr -d ' ')
	if [[ $DIAG_FILES_CLEANED -gt 0 ]]; then
		if destructive_is_dry_run; then
			log_info "[DRY RUN] Would clean $DIAG_FILES_CLEANED diagnostic report(s) older than ${DIAGNOSTIC_RETENTION_DAYS} days in ${diag_dir##*/}"
		else
			log_info "Cleaned $DIAG_FILES_CLEANED diagnostic report(s) older than ${DIAGNOSTIC_RETENTION_DAYS} days in ${diag_dir##*/}"
		fi
		CLEANED_ITEMS=$((CLEANED_ITEMS + DIAG_FILES_CLEANED))
	fi
done

# Clean downloads folder of files older than 90 days (be conservative)
DOWNLOADS_DIR="${HOME}/Downloads"
if [[ -d ${DOWNLOADS_DIR} ]]; then
	log_info "Cleaning old downloads (90+ days)"
	OLD_DOWNLOADS=$(destructive_find_delete "${DOWNLOADS_DIR}" -type f -mtime +90 | wc -l | tr -d ' ')
	if [[ $OLD_DOWNLOADS -gt 0 ]]; then
		if destructive_is_dry_run; then
			log_info "[DRY RUN] Would clean $OLD_DOWNLOADS old download files"
		else
			log_info "Cleaned $OLD_DOWNLOADS old download files"
		fi
		CLEANED_ITEMS=$((CLEANED_ITEMS + OLD_DOWNLOADS))
	fi
fi

# 8) Browser cache cleanup (optional - only very old caches)
for browser_cache in \
	"${HOME}/Library/Caches/com.google.Chrome" \
	"${HOME}/Library/Caches/com.apple.Safari" \
	"${HOME}/Library/Caches/org.mozilla.firefox"; do

	if [[ -d $browser_cache ]]; then
		# ⚡ Bolt Optimization: parameter expansion avoids process spawning
		BROWSER_NAME="${browser_cache##*/}"
		BROWSER_NAME="${BROWSER_NAME#com.*.}"
		log_info "Cleaning old browser cache: $BROWSER_NAME"
		BROWSER_FILES_CLEANED=$(destructive_find_delete "$browser_cache" -type f -mtime +14 | wc -l | tr -d ' ')
		if [[ $BROWSER_FILES_CLEANED -gt 0 ]]; then
			if destructive_is_dry_run; then
				log_info "[DRY RUN] Would clean $BROWSER_FILES_CLEANED cache files from $BROWSER_NAME"
			else
				log_info "Cleaned $BROWSER_FILES_CLEANED cache files from $BROWSER_NAME"
			fi
			CLEANED_ITEMS=$((CLEANED_ITEMS + BROWSER_FILES_CLEANED))
		fi
	fi
done

# 9) Clean old maintenance logs
MAINT_LOGS_CLEANED=0
if [[ -d $LOG_DIR ]]; then
	MAINT_LOGS_CLEANED=$(destructive_find_delete "$LOG_DIR" -type f -name "*.log" -mtime +"${LOG_RETENTION_DAYS:-60}" | wc -l | tr -d ' ')
fi
if [[ $MAINT_LOGS_CLEANED -gt 0 ]]; then
	if destructive_is_dry_run; then
		log_info "[DRY RUN] Would clean $MAINT_LOGS_CLEANED old maintenance logs"
	else
		log_info "Cleaned $MAINT_LOGS_CLEANED old maintenance logs"
	fi
	CLEANED_ITEMS=$((CLEANED_ITEMS + MAINT_LOGS_CLEANED))
fi

# 9b) Rotate launchd stdout/stderr redirects
# launchd appends to these files forever; the app's own RotatingFileHandler
# only covers its configured log_file, not the plist StandardOutPath /
# StandardErrorPath targets. Truncate in place (preserving the inode) so
# launchd keeps writing to the same file descriptor.
LAUNCHD_LOG_MAX_MB="${LAUNCHD_LOG_MAX_MB:-10}"
LAUNCHD_LOG_DIRS=(
	"$HOME/Library/Logs/email-security-pipeline"
	"$HOME/Library/Logs/maintenance"
)
LAUNCHD_LOGS_ROTATED=0
for ldir in "${LAUNCHD_LOG_DIRS[@]}"; do
	[[ -d $ldir ]] || continue
	while IFS= read -r -d '' lfile; do
		[[ -f $lfile && ! -L $lfile ]] || continue
		lsize=$(stat -c '%s' "$lfile" 2>/dev/null || stat -f '%z' "$lfile" 2>/dev/null) || continue
		lsize_mb=$((lsize / 1048576))
		if [[ $lsize_mb -ge $LAUNCHD_LOG_MAX_MB ]]; then
			if destructive_is_dry_run; then
				log_info "[DRY RUN] Would truncate ${lfile} (was ${lsize_mb}MB)"
			else
				: >"$lfile"
				log_info "Truncated ${lfile} (was ${lsize_mb}MB)"
			fi
			LAUNCHD_LOGS_ROTATED=$((LAUNCHD_LOGS_ROTATED + 1))
		fi
	done < <(find "$ldir" -maxdepth 1 -type f \( -name "*.out" -o -name "*.err" \) -print0 2>/dev/null)
done
if [[ $LAUNCHD_LOGS_ROTATED -gt 0 ]]; then
	CLEANED_ITEMS=$((CLEANED_ITEMS + LAUNCHD_LOGS_ROTATED))
fi

# 10) Report disk space after cleanup
DISK_AFTER=$(percent_used "/")
DISK_SAVED=$((DISK_BEFORE - DISK_AFTER))
log_info "Disk usage after cleanup: ${DISK_AFTER}% (saved: ${DISK_SAVED}%)"

# Final status
if destructive_is_dry_run; then
	log_info "Preview complete: ${CLEANED_ITEMS} per-sweep matches (cache/log sweeps can overlap); no changes made"
	exit 0
fi
STATUS_MSG="Cleaned ${CLEANED_ITEMS} items, saved ${DISK_SAVED}% disk space"

# Notification
if command -v terminal-notifier >/dev/null 2>&1; then
	terminal-notifier -title "System Cleanup" \
		-message "${STATUS_MSG}" \
		-group "maintenance" 2>/dev/null || true
elif command -v osascript >/dev/null 2>&1; then
	osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' -- "${STATUS_MSG}" "System Cleanup" 2>/dev/null || true
fi

log_info "System cleanup complete: ${STATUS_MSG}"
echo "System cleanup completed successfully!"
