#!/usr/bin/env bash

# Self-contained health check script with enhanced panic diagnostics
# Added timeouts to prevent hanging on slow log commands
set -euo pipefail
# The installer sets HOME in the LaunchAgent environment.
: "${HOME:?HOME must name a home directory for the current user}"

# Configuration
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
# launchd runs without a login shell; create the log dir so output is not lost.
mkdir -p "$LOG_DIR" 2>/dev/null || true
# Script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Load shared state-tracking library
if [[ -f "$SCRIPT_DIR/../lib/state.sh" ]]; then
	# shellcheck disable=SC1091
	source "$SCRIPT_DIR/../lib/state.sh"
fi

# --- Colors (Defined for interactive dashboard) ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
NC='\033[0m'

# Helper functions to sanitize counts for arithmetic
count_clean() { awk '{print $1}' | tr -d '\n'; }
to_int() { printf '%d' "${1:-0}" 2>/dev/null || echo 0; }

# Basic logging
log_info() {
	local ts
	ts="$(date '+%Y-%m-%d %H:%M:%S')"
	echo "$ts [INFO] [health_check] $*" | tee -a "$LOG_DIR/health_check.log"
}

log_warn() {
	local ts
	ts="$(date '+%Y-%m-%d %H:%M:%S')"
	echo "$ts [WARNING] [health_check] $*" | tee -a "$LOG_DIR/health_check.log"
}

# Basic utility functions
percent_used() {
	local path="${1:-/}"
	df -P "$path" | awk 'NR==2 {print $5}' | tr -d '%'
}

# Timeout wrapper for commands that might hang
run_with_timeout() {
	local timeout_seconds="$1"
	shift
	local cmd="$*"

	# Use timeout if available (installed via homebrew coreutils)
	if command -v gtimeout >/dev/null 2>&1; then
		gtimeout "$timeout_seconds" bash -c "$cmd" 2>/dev/null || echo ""
	else
		# Fallback: use background process with kill
		local output_file
		output_file=$(mktemp)
		bash -c "$cmd" >"$output_file" 2>/dev/null &
		local pid=$!
		local count=0
		while kill -0 "$pid" 2>/dev/null && [ "$count" -lt "$timeout_seconds" ]; do
			sleep 1
			count=$((count + 1))
		done
		if kill -0 $pid 2>/dev/null; then
			kill -9 $pid 2>/dev/null || true
			wait $pid 2>/dev/null || true
			echo ""
		else
			wait $pid 2>/dev/null || true
			cat "$output_file" 2>/dev/null || echo ""
		fi
		rm -f "$output_file"
	fi
}

# Preserve environment DRY_RUN override before config.env may reset it.
__dry_run_override="${DRY_RUN-}"

# Load config
CONFIG_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../conf" && pwd)/config.env"
if [[ -f $CONFIG_FILE ]]; then
	# shellcheck disable=SC1090  # intentional dynamic sourcing
	source "$CONFIG_FILE" 2>/dev/null || true
fi

# Restore environment DRY_RUN override if it was set before sourcing config.
if [[ -n $__dry_run_override ]]; then
	DRY_RUN="$__dry_run_override"
fi

log_info "Health check started"

# Honor --force by exporting FORCE_RUN so state helpers bypass caching.
for arg in "$@"; do
	if [[ $arg == "--force" ]]; then
		export FORCE_RUN=1
		break
	fi
done

REPORT=""
append() {
	REPORT+="$1"$'\n'
	log_info "$1"
}

# 1) Disk space check
ROOT_USE=$(percent_used "/")
append "Disk usage for /: ${ROOT_USE}%"

# 🛡️ Sentinel: Sanitize threshold inputs
DISK_CRIT_VAL="${DISK_CRIT_PCT:-90}"
if ! [[ $DISK_CRIT_VAL =~ ^[0-9]+$ ]]; then
	log_warn "Invalid DISK_CRIT_PCT: '$DISK_CRIT_VAL'. Using default 90."
	DISK_CRIT_VAL=90
fi

DISK_WARN_VAL="${DISK_WARN_PCT:-80}"
if ! [[ $DISK_WARN_VAL =~ ^[0-9]+$ ]]; then
	log_warn "Invalid DISK_WARN_PCT: '$DISK_WARN_VAL'. Using default 80."
	DISK_WARN_VAL=80
fi

if ((ROOT_USE >= DISK_CRIT_VAL)); then
	log_warn "Critical disk usage: ${ROOT_USE}%"
elif ((ROOT_USE >= DISK_WARN_VAL)); then
	log_warn "High disk usage: ${ROOT_USE}%"
fi

# 2) Memory check
if command -v vm_stat >/dev/null 2>&1; then
	FREE_PAGES=$(vm_stat | awk '/Pages free:/ {print $3}' | tr -d '.' || echo "0")
	PAGE_SIZE=$(vm_stat | awk '/page size of/ {print $8}' || echo "4096")
	FREE_MB=$(((FREE_PAGES * PAGE_SIZE) / 1024 / 1024))
	append "Free memory: ${FREE_MB} MB"

	# "Pages free" alone is a poor health signal: macOS deliberately keeps it low by
	# using otherwise-idle RAM for cache, so a healthy machine routinely shows tens
	# of MB free (observed 60 MB free while memory_pressure reported 35% free).
	# Judge pressure by the system's own metric instead, and keep the raw figure
	# above as informational context only.
	MEM_FREE_PCT=""
	if command -v memory_pressure >/dev/null 2>&1; then
		MEM_FREE_PCT=$(memory_pressure 2>/dev/null |
			awk -F': ' '/System-wide memory free percentage/ {gsub(/%/,"",$2); print $2}' | tr -d ' ')
	fi
	if [[ -n $MEM_FREE_PCT ]]; then
		append "Memory free percentage: ${MEM_FREE_PCT}%"
		if ((MEM_FREE_PCT < 10)); then
			log_warn "Low memory pressure headroom: ${MEM_FREE_PCT}% free"
			LOW_MEMORY=1
		fi
	elif ((FREE_MB < 100)); then
		# Fallback only when memory_pressure is unavailable.
		log_warn "Very low free memory: ${FREE_MB} MB"
		LOW_MEMORY=1
	fi
fi

# 3) System load
LOAD_AVG=$(uptime | awk -F'load averages:' '{print $2}' | sed -E 's/^[[:space:]]+//' | sed -E 's/[[:space:]]+/ /g' | tr -d "
" || echo "unknown")
append "System load averages: ${LOAD_AVG}"

# Extract 1-minute load for comparison
LOAD_1MIN=$(echo "$LOAD_AVG" | awk '{print $1}' | tr -d "," || echo "0")
CPU_COUNT=$(sysctl -n hw.ncpu 2>/dev/null || echo "1")

# Warn if load is very high (more than 2x CPU count)
if command -v bc >/dev/null 2>&1; then
	HIGH_LOAD_THRESHOLD=$(echo "$CPU_COUNT * 2" | bc 2>/dev/null || echo "9999")
	if (($(echo "$LOAD_1MIN > $HIGH_LOAD_THRESHOLD" | bc -l 2>/dev/null || echo 0))); then
		log_warn "High system load: ${LOAD_1MIN} (CPUs: ${CPU_COUNT})"
		HIGH_LOAD=1
	fi
fi

# 4) Enhanced kernel panic detection with TIMEOUT to prevent hanging
HOURS="${HEALTH_LOG_LOOKBACK_HOURS:-24}"

# 🛡️ Sentinel: Sanitize input to prevent command injection
if ! [[ $HOURS =~ ^[0-9]+$ ]]; then
	log_warn "Invalid HEALTH_LOG_LOOKBACK_HOURS value: '$HOURS'. Using default 24."
	HOURS=24
fi

PANIC_DETAILS=""
MOST_RECENT_PANIC=""

log_info "Checking for kernel panics (with 10s timeout)..."

# Check for actual panic reports first (fast - just file search)
PANIC_DIR="/Library/Logs/DiagnosticReports"
if [[ -d $PANIC_DIR ]]; then
	PANIC_REPORTS=$(find "$PANIC_DIR" -name "*panic*" -mtime -1 2>/dev/null | wc -l | count_clean || echo "0")
	PANIC_REPORTS=$(to_int "$PANIC_REPORTS")

	if ((PANIC_REPORTS > 0)); then
		# Get most recent panic file for detailed info
		MOST_RECENT_PANIC=$(find "$PANIC_DIR" -name "*panic*" -mtime -1 2>/dev/null | head -1)
		if [[ -n $MOST_RECENT_PANIC ]]; then
			PANIC_TIMESTAMP=$(stat -f "%Sm" -t "%Y-%m-%d %H:%M:%S" "$MOST_RECENT_PANIC" 2>/dev/null || echo "unknown")
			PANIC_DETAILS="Most recent panic: $(basename "$MOST_RECENT_PANIC") at $PANIC_TIMESTAMP"
			log_warn "Found panic report: $MOST_RECENT_PANIC"
		fi

		append "⚠️ Actual kernel panic reports in last ${HOURS}h: ${PANIC_REPORTS}"
		append "$PANIC_DETAILS"
		log_warn "Found ${PANIC_REPORTS} kernel panic reports!"
	else
		# Look for genuine kernel panic messages in system logs
		# Cache results for 24 hours (default) to avoid repeated expensive log show calls.
		LOG_SHOW_TTL=${HEALTH_LOG_SHOW_TTL:-86400}
		panic_from_cache=0
		if ! state_force_run_requested && ! state_ttl_expired "$(state_get_last_run "health_check_log_show_panic")" "$LOG_SHOW_TTL"; then
			REAL_KPANIC=$(state_get_cache "health_check_log_show_panic" | tr -d '[:space:]')
			REAL_KPANIC=$(to_int "$REAL_KPANIC")
			PANIC_DETAILS=$(state_get_cache "health_check_log_show_panic_details")
			panic_from_cache=1
			log_info "Using cached panic log search results (TTL not expired)"
		else
			# IMPORTANT: Use timeout to prevent hanging
			log_info "Searching system logs for panic messages (this may take up to 10 seconds)..."

			PANIC_SEARCH_CMD='log show --predicate '"'"'eventMessage CONTAINS "kernel panic" OR eventMessage CONTAINS "panic(cpu"'"'"' --last "'"${HOURS}"'h" 2>/dev/null | wc -l'
			REAL_KPANIC=$(run_with_timeout 10 "$PANIC_SEARCH_CMD" | count_clean || echo "0")
			REAL_KPANIC=$(to_int "$REAL_KPANIC")

			if [[ -z $REAL_KPANIC ]] || [[ $REAL_KPANIC == "0" ]]; then
				log_info "Log search completed (or timed out) - no panic messages found"
				REAL_KPANIC=0
			fi

			state_set_cache "health_check_log_show_panic" "$REAL_KPANIC"
			state_set_last_run "health_check_log_show_panic"
		fi

		if ((REAL_KPANIC > 0)); then
			if [[ $panic_from_cache -ne 1 ]]; then
				# Try to get panic details with timeout
				PANIC_LOG_CMD='log show --predicate '"'"'eventMessage CONTAINS "kernel panic"'"'"' --last "'"${HOURS}"'h" --style compact 2>/dev/null | head -5'
				PANIC_LOG_SAMPLE=$(run_with_timeout 5 "$PANIC_LOG_CMD" || echo "")

				if [[ -n $PANIC_LOG_SAMPLE ]]; then
					PANIC_TIMESTAMP=$(echo "$PANIC_LOG_SAMPLE" | head -1 | awk '{print $1, $2}' || echo "unknown")
					PANIC_DETAILS="Panic messages in logs (timestamp: $PANIC_TIMESTAMP)"
				fi

				state_set_cache "health_check_log_show_panic_details" "$PANIC_DETAILS"
			fi

			append "⚠️ Potential kernel panics in last ${HOURS}h: ${REAL_KPANIC}"
			append "$PANIC_DETAILS"
			log_warn "Found ${REAL_KPANIC} potential kernel panic messages"
		else
			append "Kernel panics in last ${HOURS}h: 0 (system stable)"
		fi
	fi
else
	append "Kernel panic directory not accessible: $PANIC_DIR"
fi

log_info "Panic detection completed"

# 5) Check for failed, unloaded, or missing-target maintenance launch agents
# launchctl list columns: $1=PID (or -), $2=Status/ExitCode, $3=Label
# Only flag non-zero exit status when $1 == "-" (not currently running); running
# KeepAlive daemons retain their previous exit status (e.g. 143 from SIGTERM).
LAUNCHCTL_LIST_OUT="$(launchctl list 2>/dev/null || true)"
FAILED_JOBS="$(awk 'NR>1 && $1 == "-" && $3 ~ /^(com\.abhimehrotra\.maint\.|com\.speedybee\.)/ && $2 ~ /^-?[1-9][0-9]*$/ {print $3"(exit="$2")"}' <<<"$LAUNCHCTL_LIST_OUT" | paste -sd' ' - || true)"
LAUNCHAGENTS_CHECK_DIR="${LAUNCHAGENTS_DIR:-$HOME/Library/LaunchAgents}"
UNLOADED_OR_MISSING_AGENTS=()
shopt -s nullglob
for maint_plist in "$LAUNCHAGENTS_CHECK_DIR"/com.abhimehrotra.maint.*.plist; do
	plist_base="${maint_plist##*/}"
	maint_label="${plist_base%.plist}"
	if ! awk -v lbl="$maint_label" 'NR>1 && $3 == lbl {found=1; exit} END {exit(found ? 0 : 1)}' <<<"$LAUNCHCTL_LIST_OUT"; then
		UNLOADED_OR_MISSING_AGENTS+=("${maint_label}(unloaded)")
	fi
	target_script="$(
		python3 - "$maint_plist" <<'PY' 2>/dev/null || true
import plistlib, pathlib, sys
data = plistlib.loads(pathlib.Path(sys.argv[1]).read_bytes())
args = data.get("ProgramArguments") or []
for arg in args[1:]:
    if isinstance(arg, str) and not arg.startswith("-") and ("/" in arg or arg.endswith(".sh")):
        print(arg)
        break
PY
	)"
	if [[ -n $target_script && ! -x $target_script ]]; then
		UNLOADED_OR_MISSING_AGENTS+=("${maint_label}(missing:${target_script})")
	fi
done
shopt -u nullglob
if [[ ${#UNLOADED_OR_MISSING_AGENTS[@]} -gt 0 ]]; then
	FAILED_JOBS="${FAILED_JOBS:+${FAILED_JOBS} }${UNLOADED_OR_MISSING_AGENTS[*]}"
fi
if [[ -n ${FAILED_JOBS} ]]; then
	append "Launch agents with issues: ${FAILED_JOBS}"
	log_warn "Found launch agent issues: ${FAILED_JOBS}"
else
	append "Launch agents: All running normally"
fi

# 6) Homebrew check
if command -v brew >/dev/null 2>&1; then
	# Cache brew doctor results for 24 hours (default) to avoid repeated expensive calls.
	BREW_TTL=${HEALTH_BREW_TTL:-86400}
	if ! state_force_run_requested && ! state_ttl_expired "$(state_get_last_run "health_check_brew_doctor")" "$BREW_TTL"; then
		BREW_DOC=$(state_get_cache "health_check_brew_doctor")
		log_info "Using cached brew doctor results (TTL not expired)"
	else
		BREW_DOC=$(brew doctor 2>&1 | head -10 || true)

		state_set_cache "health_check_brew_doctor" "$BREW_DOC"
		state_set_last_run "health_check_brew_doctor"
	fi

	HAS_ISSUES=0
	if [[ ${BREW_DOC} != *"Your system is ready to brew"* ]]; then
		HAS_ISSUES=1
	fi

	if [[ $HAS_ISSUES -eq 1 ]]; then
		append "brew doctor issues detected:"
		append "${BREW_DOC}"
		log_warn "Homebrew doctor found issues"
	else
		append "brew doctor: System ready to brew"
	fi

fi

# 7) Software updates check (skip if running automated to avoid password prompts)
if [[ ${AUTOMATED_RUN:-0} == "1" ]] || [[ -n ${SUDO_USER:-} ]] || [[ $EUID -ne 0 ]]; then
	# Skip software update check during automated runs to avoid password prompts
	append "Software updates: Skipped (automated run)"
	log_info "Software update check skipped to avoid password prompts"
else
	SWU=$(/usr/sbin/softwareupdate -l 2>&1 || true)
	if grep -qi "No new software available" <<<"$SWU"; then
		append "Software updates: None available"
	elif grep -qi "restart.*required\|reboot.*required" <<<"$SWU"; then
		append "Software updates: RESTART REQUIRED"
		log_warn "Software updates require restart"
	else
		UPDATE_COUNT=$(grep -c "recommended" <<<"$SWU" || echo "0")
		append "Software updates: ${UPDATE_COUNT} available"
	fi
fi

# 8) Network connectivity check
if ping -c 1 8.8.8.8 >/dev/null 2>&1; then
	append "Network connectivity: OK"
else
	append "Network connectivity: ISSUES DETECTED"
	log_warn "Network connectivity problems detected"
fi

# 9) Check for crash logs and diagnostic reports
CRASH_LOGS=$(find "${HOME}/Library/Logs/DiagnosticReports" -name "*.crash" -mtime -1 2>/dev/null | wc -l | count_clean || echo "0")
CRASH_LOGS=$(to_int "$CRASH_LOGS")
DIAGNOSTIC_REPORTS=$(find "${HOME}/Library/Logs/DiagnosticReports" -name "*.ips" -mtime -1 2>/dev/null | wc -l | count_clean || echo "0")
DIAGNOSTIC_REPORTS=$(to_int "$DIAGNOSTIC_REPORTS")
append "Recent crash logs (last 24h): ${CRASH_LOGS}"
append "Recent diagnostic reports (last 24h): ${DIAGNOSTIC_REPORTS}"

if ((CRASH_LOGS > 0)); then
	log_warn "Found ${CRASH_LOGS} recent crash logs"
fi
if ((DIAGNOSTIC_REPORTS > 5)); then
	log_warn "Found ${DIAGNOSTIC_REPORTS} recent diagnostic reports (threshold: 5)"
fi

# 10) Background service monitoring
# ⚡ Bolt Optimization: Use pgrep to avoid ps aux and multiple process spawns overhead
WIDGET_COUNT=$(pgrep -f "\.appex/Contents/MacOS" | wc -l | tr -d ' ')
WIDGET_COUNT=$(to_int "$WIDGET_COUNT")
append "Widget extensions running: ${WIDGET_COUNT}"
if ((WIDGET_COUNT > 60)); then
	log_warn "High widget count: ${WIDGET_COUNT} (threshold: 60)"
fi

# 11) Battery status (for MacBooks)
if command -v pmset >/dev/null 2>&1; then
	BATTERY_INFO=$(pmset -g batt 2>/dev/null | grep -v "Battery Power" | tail -1 || true)
	if [[ -n ${BATTERY_INFO} ]]; then
		append "Battery status: ${BATTERY_INFO}"

		# Extract battery percentage
		BATTERY_PCT=$(echo "$BATTERY_INFO" | grep -o '[0-9]*%' | tr -d '%' || echo "100")
		if ((BATTERY_PCT < 10)); then
			log_warn "Low battery: ${BATTERY_PCT}%"
		fi
	fi
fi

# Save report
REPORT_FILE="${LOG_DIR}/health_report-$(date +%Y%m%d-%H%M).txt"
printf "%s\n" "${REPORT}" >"${REPORT_FILE}"
log_info "Health report saved to ${REPORT_FILE}"

# Determine overall health status
HEALTH_ISSUES=0
ISSUE_REASONS=()
LOW_MEMORY=${LOW_MEMORY:-0}
HIGH_LOAD=${HIGH_LOAD:-0}

# Memory and load are counted here. They were previously only logged as warnings,
# so a run with 64 MB free and load 76.31 on 8 CPUs still reported "System healthy".
if [[ $LOW_MEMORY -eq 1 ]]; then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("Low memory ${FREE_MB:-?} MB")
fi

if [[ $HIGH_LOAD -eq 1 ]]; then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("High load ${LOAD_1MIN:-?}")
fi

if [[ ${ROOT_USE:-0} -ge ${DISK_WARN_VAL:-80} ]]; then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("Disk ${ROOT_USE:-?}%")
fi

PANIC_REPORTS_INT=${PANIC_REPORTS:-0}
REAL_KPANIC_INT=${REAL_KPANIC:-0}
PANIC_COUNT=$((PANIC_REPORTS_INT + REAL_KPANIC_INT))

if ((PANIC_COUNT > 0)); then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("Panics ${PANIC_COUNT}")
fi

if [[ ${CRASH_LOGS:-0} -gt 0 ]]; then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("Crash logs ${CRASH_LOGS}")
fi

if [[ ${DIAGNOSTIC_REPORTS:-0} -gt 5 ]]; then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("Diagnostic reports ${DIAGNOSTIC_REPORTS}")
fi

if [[ -n ${FAILED_JOBS} ]]; then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("Launch agents failed")
fi

if [[ ${WIDGET_COUNT:-0} -gt 60 ]]; then
	HEALTH_ISSUES=$((HEALTH_ISSUES + 1))
	ISSUE_REASONS+=("Widgets ${WIDGET_COUNT}")
fi

if ((HEALTH_ISSUES > 0)); then
	HEALTH_STATUS="⚠️ Issues detected (${HEALTH_ISSUES})"
	log_warn "Health check found ${HEALTH_ISSUES} potential issues"
else
	HEALTH_STATUS="✅ System healthy"
fi

# Build a concise reasons string
REASONS_STR=""
if [[ ${#ISSUE_REASONS[@]} -gt 0 ]]; then
	REASONS_STR=$(
		IFS=", "
		echo "${ISSUE_REASONS[*]}"
	)
fi

# Enhanced notification with panic details
if [[ ${MAINTENANCE_NO_NOTIFY:-0} != "1" ]]; then
	if command -v terminal-notifier >/dev/null 2>&1; then
		if ((HEALTH_ISSUES > 0)); then
			# Build detailed notification message
			NOTIFICATION_MSG="Disk: ${ROOT_USE:-?}% | ${REASONS_STR}"

			if ((PANIC_COUNT > 0)); then
				# Add best available detail line (panic file or timestamp)
				if [[ -n $PANIC_DETAILS ]]; then
					NOTIFICATION_MSG+="\n${PANIC_DETAILS}"
				fi

				# Provide actionable report (panic analyzer writes a report + opens when interactive)
				terminal-notifier -title "Health Check" \
					-subtitle "${HEALTH_ISSUES} issue(s): ${REASONS_STR}" \
					-message "$NOTIFICATION_MSG" \
					-group "maintenance" \
					-execute "$SCRIPT_DIR/panic_analyzer.sh" 2>/dev/null || true
			else
				terminal-notifier -title "Health Check" \
					-subtitle "${HEALTH_ISSUES} issue(s): ${REASONS_STR}" \
					-message "$NOTIFICATION_MSG" \
					-group "maintenance" \
					-execute "$HOME/Library/Maintenance/bin/view_logs.sh health_check" 2>/dev/null || true
			fi
		else
			terminal-notifier -title "Health Check" \
				-subtitle "System healthy" \
				-message "Disk: ${ROOT_USE:-?}% | No issues detected" \
				-group "maintenance" 2>/dev/null || true
		fi
	elif command -v osascript >/dev/null 2>&1; then
		NOTIFICATION_TEXT="${HEALTH_STATUS} | Disk: ${ROOT_USE:-?}%"
		if [[ -n $REASONS_STR ]]; then
			NOTIFICATION_TEXT+=$'\n'"${REASONS_STR}"
		fi
		if ((PANIC_COUNT > 0)) && [[ -n $PANIC_DETAILS ]]; then
			NOTIFICATION_TEXT+=$'\n'"${PANIC_DETAILS}"
		fi
		osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' -- "${NOTIFICATION_TEXT}" "Health Check" 2>/dev/null || true
	fi
fi

log_info "Health check complete: ${HEALTH_STATUS}"
echo "Health check completed successfully!"

# Interactive Dashboard
if [ -t 1 ]; then
	print_dashboard() {
		echo ""
		# 70 chars wide
		local border="────────────────────────────────────────────────────────────────────"
		echo -e "${BOLD}${BLUE}┌─ SYSTEM HEALTH DASHBOARD ${border:0:42}┐${NC}"

		# Row 1
		local disk_color=$GREEN
		if ((${ROOT_USE:-0} >= ${DISK_WARN_VAL:-80})); then disk_color=$YELLOW; fi
		if ((${ROOT_USE:-0} >= ${DISK_CRIT_VAL:-90})); then disk_color=$RED; fi

		local mem_color=$GREEN
		if ((${FREE_MB:-0} < 100)); then mem_color=$RED; fi

		local disk_str="Disk: ${ROOT_USE:-?}%"
		local mem_str="Mem Free: ${FREE_MB:-?}MB"

		printf "│ ${disk_color}%-32s${NC} ${mem_color}%-33s${NC} │\n" "$disk_str" "$mem_str"

		# Row 2
		local load_color=$GREEN
		if (($(echo "${LOAD_1MIN:-0} > 4" | bc -l 2>/dev/null || echo 0))); then load_color=$YELLOW; fi

		local batt_str="Battery: N/A"
		local batt_color=$GREEN
		if [[ -n ${BATTERY_PCT-} ]]; then
			if ((BATTERY_PCT < 20)); then batt_color=$RED; fi
			batt_str="Battery: ${BATTERY_PCT}%"
		fi

		local load_str="Load: ${LOAD_1MIN:-?}"

		printf "│ ${load_color}%-32s${NC} ${batt_color}%-33s${NC} │\n" "$load_str" "$batt_str"

		echo -e "${BOLD}${BLUE}├${border}┤${NC}"

		if ((HEALTH_ISSUES > 0)); then
			echo -e "│ ${RED}${BOLD}ISSUES DETECTED (${HEALTH_ISSUES}):${NC}                                              │"
			for reason in "${ISSUE_REASONS[@]}"; do
				local clean_reason="${reason:0:64}"
				printf "│ ${RED}• %-64s${NC} │\n" "$clean_reason"
			done
		else
			echo -e "│ ${GREEN}${BOLD}✅  SYSTEM IS HEALTHY${NC}                                               │"
			echo -e "│    No critical issues found.                                       │"
		fi

		echo -e "${BOLD}${BLUE}└${border}┘${NC}"
		echo ""
	}
	print_dashboard
fi
