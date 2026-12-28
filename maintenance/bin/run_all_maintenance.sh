#!/bin/bash

# Master Maintenance Script
# Orchestrates all maintenance tasks with proper logging and error handling
# Created: $(date)

set -euo pipefail

# --- Colors (Defined early for help message) ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
NC='\033[0m'

# --- Spinner Characters (Global) ---
SPIN_CHARS_UNICODE=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏)
SPIN_CHARS_ASCII=('|' '/' '-' '\\')
if [[ ${LC_CTYPE-} == *"UTF-8"* ]] || [[ ${LC_ALL-} == *"UTF-8"* ]] || [[ ${LANG-} == *"UTF-8"* ]]; then
	SPIN_CHARS=("${SPIN_CHARS_UNICODE[@]}")
else
	SPIN_CHARS=("${SPIN_CHARS_ASCII[@]}")
fi

# Configuration
RUN_START=$(date +%s)
export RUN_START
export AUTOMATED_RUN="${AUTOMATED_RUN-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ $SCRIPT_DIR == "$HOME/Library/Maintenance/bin" ]]; then
	LOG_DIR="$HOME/Library/Logs/maintenance"
else
	LOG_DIR="$SCRIPT_DIR/../tmp"
fi

print_help() {
	echo -e "${BOLD}${BLUE}🛠️  Master Maintenance Script${NC}"
	echo -e "Orchestrates system maintenance tasks with logging, locking, and summaries."
	echo -e ""
	echo -e "${BOLD}Usage:${NC} $(basename "$0") [command]"
	echo -e ""
	echo -e "${BOLD}Commands:${NC}"
	echo -e "  ${GREEN}weekly${NC}   Run weekly maintenance tasks (Cleanup, Node, Google Drive, Optimizers)"
	echo -e "           ${YELLOW}(Default if no argument provided)${NC}"
	echo -e "  ${GREEN}monthly${NC}  Run monthly deep cleaning tasks (System/Editor/Deep cleaner)"
	echo -e "  ${GREEN}health${NC}   Run system health check only"
	echo -e "  ${GREEN}quick${NC}    Run quick system cleanup"
	echo -e "  ${GREEN}help${NC}     Show this help message"
	echo -e ""
	echo -e "${BOLD}Features:${NC}"
	echo -e "  • 🔒 Prevents concurrent runs"
	echo -e "  • 📝 Logs to $LOG_DIR"
	echo -e "  • 📊 Generates summary report"
	echo -e ""
}

# Check for help argument before acquiring lock or creating logs
if [[ ${1-} == "-h" || ${1-} == "--help" || ${1-} == "help" ]]; then
	print_help
	exit 0
fi

LOCK_CONTEXT_LOG="$LOG_DIR/lock_context_$(date +%Y%m%d-%H%M%S).log"
TIMESTAMP=$(date "+%Y%m%d_%H%M%S")
MASTER_LOG="$LOG_DIR/maintenance_master_$TIMESTAMP.log"
PARALLEL_RESULTS_LOG="$LOG_DIR/parallel_results_$TIMESTAMP.tmp"

# Global array to store results for summary
declare -a SUMMARY_RESULTS=()

# Ensure log directory exists
mkdir -p "$LOG_DIR"

# Lock file location (inside LOG_DIR to avoid /tmp vulnerabilities)
LOCK_DIR="$LOG_DIR/run_all_maintenance.lock"

# --- Locking Mechanism ---
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
	if [[ -d $LOCK_DIR ]]; then
		# Cross-platform stat check (macOS vs Linux)
		if stat -f %m "$LOCK_DIR" >/dev/null 2>&1; then
			LOCK_TIME=$(stat -f %m "$LOCK_DIR") # macOS
		else
			LOCK_TIME=$(stat -c %Y "$LOCK_DIR" 2>/dev/null || date +%s) # Linux
		fi

		LOCK_AGE=$(($(date +%s) - LOCK_TIME))
		if [[ ${LOCK_AGE} -gt 7200 ]]; then
			LOCK_MSG="WARNING: Removing stale lock (age: $((LOCK_AGE / 60)) minutes)"
			echo "$LOCK_MSG"
			echo "$(date '+%Y-%m-%d %H:%M:%S') [WARNING] $LOCK_MSG" >>"$LOCK_CONTEXT_LOG"
			rm -rf "$LOCK_DIR" 2>/dev/null || true
			if ! mkdir "$LOCK_DIR" 2>/dev/null; then
				echo "ERROR: Failed to acquire lock after stale removal"
				exit 1
			fi
		else
			echo "Another instance is already running (age: $((LOCK_AGE / 60)) min)"
			exit 0
		fi
	elif [[ -e $LOCK_DIR || -L $LOCK_DIR ]]; then
		# 🛡️ Sentinel: Fixed logic flaw where script continued if LOCK_DIR existed but wasn't a directory
		echo "ERROR: Failed to acquire lock (path exists but is not a directory): $LOCK_DIR"
		exit 1
	else
		echo "ERROR: Failed to acquire lock (permission denied or other error): $LOCK_DIR"
		exit 1
	fi
fi
# Cleanup trap
trap 'rm -rf "$LOCK_DIR" "$LOG_DIR"/status_*_"$TIMESTAMP".log "$PARALLEL_RESULTS_LOG" 2>/dev/null || true' EXIT INT TERM

# Initialize master log
echo "=== Master Maintenance Run Started: $(date) ===" | tee "$MASTER_LOG"

# --- Global Helper Functions ---

# Helper to log to target (file or stdout)
# Usage: log_status "Message" [log_file]
log_status() {
	local msg="$1"
	local target="${2:-$MASTER_LOG}"

	if [[ $target == "/dev/stdout" ]]; then
		echo -e "$msg"
	else
		echo -e "$msg" | tee -a "$target"
	fi
}

# Progress spinner for long-running tasks
# Usage: spinner PID [Label]
spinner() {
	local pid=$1
	local label="${2:-Running...}"
	local delay=0.1
	local i=0
	local num_chars=${#SPIN_CHARS[@]}

	# Only show spinner if running interactively (TTY) and not redirecting to file only
	# Also disable in CI environments to prevent log clutter
	if [ -t 1 ] && [ -z "${CI-}" ]; then
		# Hide cursor
		[ -t 1 ] && [ -z "${CI-}" ] && tput civis 2>/dev/null || true

		# Trap to restore cursor if interrupted
		trap '[ -t 1 ] && [ -z "${CI-}" ] && tput cnorm 2>/dev/null || true; printf "\r\033[K"; exit' INT TERM

		local start_time
		start_time=$(date +%s)
		local elapsed=0
		local update_counter=0
		while kill -0 "$pid" 2>/dev/null; do
			# Update elapsed time only every 10 iterations (every second)
			if ((update_counter % 10 == 0)); then
				local current_time
				current_time=$(date +%s)
				elapsed=$((current_time - start_time))
			fi

			# Print spinner and elapsed time
			# \r moves to start, \033[K (optional) or spaces to clear
			printf "\r %s  %s (%ds)   " "${SPIN_CHARS[i]}" "$label" "$elapsed"

			i=$(((i + 1) % num_chars))
			update_counter=$((update_counter + 1))
			sleep $delay
		done

		# Restore cursor
		[ -t 1 ] && [ -z "${CI-}" ] && tput cnorm 2>/dev/null || true

		# Clear spinner line completely
		printf "\r\033[K"

		# Remove trap
		trap - INT TERM
	else
		# If not interactive or in CI, do nothing (caller handles wait)
		:
	fi
}

# Wait for multiple PIDs with spinner
# Usage: wait_for_pids "pid1 pid2 ..." [Label]
wait_for_pids() {
	local pids_list="$1"
	local label="${2:-Running parallel tasks...}"
	local delay=0.1
	local i=0
	local num_chars=${#SPIN_CHARS[@]}

	if [ -t 1 ] && [ -z "${CI-}" ]; then
		[ -t 1 ] && [ -z "${CI-}" ] && tput civis 2>/dev/null || true
		trap '[ -t 1 ] && [ -z "${CI-}" ] && tput cnorm 2>/dev/null || true; printf "\r\033[K"; trap - INT TERM; kill -s INT $$' INT TERM

		local start_time
		start_time=$(date +%s)
		local elapsed=0
		local update_counter=0

		while true; do
			local running_count=0
			local any_running=false

			for pid in $pids_list; do
				if kill -0 "$pid" 2>/dev/null; then
					any_running=true
					running_count=$((running_count + 1))
				fi
			done

			if [[ $any_running == "false" ]]; then
				break
			fi

			if ((update_counter % 10 == 0)); then
				local current_time
				current_time=$(date +%s)
				elapsed=$((current_time - start_time))
			fi

			# Update label with count if multiple tasks were running
			local status_label="$label"
			if [[ $running_count -gt 1 ]]; then
				status_label="$label ($running_count active)"
			fi

			printf "\r %s  %s (%ds)   " "${SPIN_CHARS[i]}" "$status_label" "$elapsed"

			i=$(((i + 1) % num_chars))
			update_counter=$((update_counter + 1))
			sleep $delay
		done

		[ -t 1 ] && [ -z "${CI-}" ] && tput cnorm 2>/dev/null || true
		printf "\r\033[K"
		trap - INT TERM

		# Ensure we reap exit codes, though we don't use them here directly
		for pid in $pids_list; do
			wait "$pid" 2>/dev/null || true
		done
	else
		for pid in $pids_list; do
			wait "$pid" || true
		done
	fi
}

# Add result to summary (handles writing to file if in subshell)
# Usage: register_result "Script Name" "Status" "Is_Parallel_Subshell" "Duration" "Task Type"
register_result() {
	local name="$1"
	local status="$2"
	local is_subshell="${3:-false}"
	local duration="${4:-0s}"
	local type="${5:-maintenance}"

	if [[ $is_subshell == "true" ]]; then
		echo "${name}|${status}|${duration}|${type}" >>"$PARALLEL_RESULTS_LOG"
	else
		SUMMARY_RESULTS+=("${name}|${status}|${duration}|${type}")
	fi
}

# Wrapper to run a script
# Usage: run_script script_name task_type [log_target] [is_parallel]
run_script() {
	local script_name="$1"
	local task_type="${2:-maintenance}"
	local log_target="${3:-$MASTER_LOG}"
	local is_parallel="${4:-false}"
	local script_action="${5:-}"

	local script_path="$SCRIPT_DIR/$script_name"
	local log_file="$LOG_DIR/${script_name%.sh}_$TIMESTAMP.log"
	local smart_scheduler="$SCRIPT_DIR/smart_scheduler.sh"
	local clean_name="${script_name%.sh}"

	local start_time
	local end_time
	local duration_sec
	local duration_fmt

	if [[ -f $script_path && -x $script_path ]]; then
		log_status "Running $script_name..." "$log_target"

		# Apply smart delay if scheduler is available (bypass when FORCE_RUN=1)
		if [[ ${FORCE_RUN:-0} != "1" && -f $smart_scheduler && -x $smart_scheduler ]]; then
			"$smart_scheduler" delay "$clean_name" "$task_type" 2>&1 | tee -a "$log_target" || true
		fi

		start_time=$(date +%s)

		# Execute script
		if [[ $is_parallel == "true" ]]; then
			# Run directly for parallel (background) tasks
			if "$script_path" ${script_action:+"$script_action"} >"$log_file" 2>&1; then
				end_time=$(date +%s)
				duration_sec=$((end_time - start_time))
				duration_fmt="${duration_sec}s"

				log_status "✅ $script_name completed in $duration_fmt" "$log_target"
				register_result "$clean_name" "✅ Success" "$is_parallel" "$duration_fmt" "$task_type"
				return 0
			else
				end_time=$(date +%s)
				duration_sec=$((end_time - start_time))
				duration_fmt="${duration_sec}s"

				log_status "❌ $script_name failed (see $log_file)" "$log_target"
				register_result "$clean_name" "❌ Failed" "$is_parallel" "$duration_fmt" "$task_type"
				return 1
			fi
		else
			# Run with spinner for serial tasks
			"$script_path" ${script_action:+"$script_action"} >"$log_file" 2>&1 &
			local pid=$!

			spinner $pid "Running $clean_name..."

			local exit_code=0
			wait "$pid" || exit_code=$?

			end_time=$(date +%s)
			duration_sec=$((end_time - start_time))
			duration_fmt="${duration_sec}s"

			if [[ $exit_code -eq 0 ]]; then
				log_status "✅ $script_name completed in $duration_fmt" "$log_target"
				register_result "$clean_name" "✅ Success" "$is_parallel" "$duration_fmt" "$task_type"
				return 0
			else
				log_status "❌ $script_name failed (see $log_file)" "$log_target"
				if [[ -f $log_file ]]; then
					log_status "$(grep -v "^$" "$log_file" | tail -n 3 | sed 's/^/   /' || true)" "$log_target"
				fi
				register_result "$clean_name" "❌ Failed" "$is_parallel" "$duration_fmt" "$task_type"
				return 1
			fi
		fi
	else
		log_status "⚠️  $script_name not found/executable" "$log_target"
		register_result "$clean_name" "⚠️  Missing" "$is_parallel" "0s" "$task_type"
		return 1
	fi
}

# --- Task Groups ---

# Function to run lightweight scripts (weekly)
run_weekly_maintenance() {
	echo "=== Weekly Maintenance Tasks ===" | tee -a "$MASTER_LOG"

	# Serial weekly tasks
	run_script "quick_cleanup.sh" "cleanup" || true
	run_script "node_maintenance.sh" "maintenance" || true
	run_script "google_drive_monitor.sh" "maintenance" || true

	echo "Starting parallel optimization tasks..." | tee -a "$MASTER_LOG"

	local service_status="$LOG_DIR/status_service_optimizer_$TIMESTAMP.log"
	local perf_status="$LOG_DIR/status_performance_optimizer_$TIMESTAMP.log"
	local pids=""

	# Note: Passed "true" as 4th arg to indicate parallel execution
	(run_script "service_optimizer.sh" "optimization" "$service_status" "true") &
	pids="$pids $!"

	# Pass the "optimize" action explicitly. Without it the script prints its usage
	# text and exits 0, which the orchestrator reported as a 0-second "Success".
	(run_script "performance_optimizer.sh" "optimization" "$perf_status" "true" "optimize") &
	pids="$pids $!"

	wait_for_pids "$pids" "Running optimization tasks..."

	cat "$service_status" "$perf_status" >>"$MASTER_LOG" 2>/dev/null || true

	if [[ -f $PARALLEL_RESULTS_LOG ]]; then
		while IFS= read -r line; do
			SUMMARY_RESULTS+=("$line")
		done <"$PARALLEL_RESULTS_LOG"
	fi

	echo "Parallel optimization tasks completed." | tee -a "$MASTER_LOG"
}

# Function to run comprehensive scripts (monthly)
run_monthly_maintenance() {
	echo "=== Monthly Maintenance Tasks ===" | tee -a "$MASTER_LOG"

	echo "Starting monthly parallel cleanup tasks..." | tee -a "$MASTER_LOG"

	local system_cleanup_status="$LOG_DIR/status_system_cleanup_$TIMESTAMP.log"
	local editor_cleanup_status="$LOG_DIR/status_editor_cleanup_$TIMESTAMP.log"
	local pids=""

	# Force system_cleanup to run even when the 1st of the month falls on a Monday,
	# because the monthly LaunchAgent is the intended caller on the 1st.
	(FORCE_RUN=1 run_script "system_cleanup.sh" "cleanup" "$system_cleanup_status" "true") &
	pids="$pids $!"

	(run_script "editor_cleanup.sh" "cleanup" "$editor_cleanup_status" "true") &
	pids="$pids $!"

	wait_for_pids "$pids" "Running cleanup tasks..."

	cat "$system_cleanup_status" "$editor_cleanup_status" >>"$MASTER_LOG" 2>/dev/null || true

	if [[ -f $PARALLEL_RESULTS_LOG ]]; then
		while IFS= read -r line; do
			SUMMARY_RESULTS+=("$line")
		done <"$PARALLEL_RESULTS_LOG"
	fi

	echo "Monthly parallel tasks completed." | tee -a "$MASTER_LOG"

	echo "Running deep cleaner with caution..." | tee -a "$MASTER_LOG"
	run_script "deep_cleaner.sh" "cleanup" || true
}

# Function to print summary table
print_summary() {
	# Calculate total duration
	local current_time
	current_time=$(date +%s)
	local total_duration
	total_duration=$((current_time - RUN_START))
	local total_fmt
	if ((total_duration > 60)); then
		total_fmt="$((total_duration / 60))m $((total_duration % 60))s"
	else
		total_fmt="${total_duration}s"
	fi

	echo "" | tee -a "$MASTER_LOG"
	echo "┌────────────────────────────────────────────────────────────────────────┐" | tee -a "$MASTER_LOG"
	echo "│                        MAINTENANCE RUN SUMMARY                         │" | tee -a "$MASTER_LOG"
	echo "├────────────────────────────────────────────────────────────────────────┤" | tee -a "$MASTER_LOG"

	# Header row
	printf "│ %-12s │ %-40s │ %-10s │\n" "STATUS" "TASK" "DURATION" | tee -a "$MASTER_LOG"
	echo "├──────────────┼──────────────────────────────────────────┼────────────┤" | tee -a "$MASTER_LOG"

	if [[ ${#SUMMARY_RESULTS[@]} -eq 0 ]]; then
		echo "│ No tasks recorded.                                                     │" | tee -a "$MASTER_LOG"
	else
		for entry in "${SUMMARY_RESULTS[@]}"; do
			IFS="|" read -r name status duration type <<<"$entry"

			# Prepare padded string and color
			local status_text=""
			local color=""

			if [[ $status == *"Success"* ]]; then
				status_text="✅ Success  "
				color="$GREEN"
			elif [[ $status == *"Failed"* ]]; then
				status_text="❌ Failed   "
				color="$RED"
			elif [[ $status == *"Missing"* ]]; then
				status_text="⚠️  Missing  "
				color="$YELLOW"
			else
				status_text="$(printf "%-12s" "$status")"
				color=""
			fi

			# Select icon based on type
			local icon="📋"
			case "$type" in
			"critical") icon="🚑" ;;
			"cleanup") icon="🧹" ;;
			"maintenance") icon="🔧" ;;
			"optimization") icon="⚡" ;;
			esac

			# Add icon to name
			name="$icon $name"

			# Truncate name if too long
			if [[ ${#name} -gt 39 ]]; then
				name="${name:0:36}..."
			fi

			# Print row with colors (ANSI codes)
			printf "│ ${color}%s${NC} │ %-39s │ %-10s │\n" "$status_text" "$name" "$duration" | tee -a "$MASTER_LOG"
		done
	fi

	# Footer with Total Duration
	echo "├──────────────┴──────────────────────────────────────────┼────────────┤" | tee -a "$MASTER_LOG"
	printf "│ %55s │ %-10s │\n" "TOTAL DURATION" "$total_fmt" | tee -a "$MASTER_LOG"
	echo "└─────────────────────────────────────────────────────────┴────────────┘" | tee -a "$MASTER_LOG"

	# Check overall status
	local any_failed=false
	local any_missing=false

	if [[ ${#SUMMARY_RESULTS[@]} -gt 0 ]]; then
		for entry in "${SUMMARY_RESULTS[@]}"; do
			if [[ $entry == *"Failed"* ]]; then
				any_failed=true
				break
			elif [[ $entry == *"Missing"* ]]; then
				any_missing=true
			fi
		done
	fi

	echo "" | tee -a "$MASTER_LOG"
	if [[ $any_failed == "true" ]]; then
		echo -e "${RED}${BOLD}⚠️  MAINTENANCE COMPLETED WITH ERRORS${NC}" | tee -a "$MASTER_LOG"
		echo -e "Please review the logs for details." | tee -a "$MASTER_LOG"
	elif [[ $any_missing == "true" ]]; then
		echo -e "${YELLOW}${BOLD}⚠️  MAINTENANCE COMPLETED WITH WARNINGS (Missing Scripts)${NC}" | tee -a "$MASTER_LOG"
	else
		echo -e "${GREEN}${BOLD}✨ MAINTENANCE COMPLETED SUCCESSFULLY ✨${NC}" | tee -a "$MASTER_LOG"
		echo -e "System is clean and optimized." | tee -a "$MASTER_LOG"
	fi

	# Link to log directory
	if [[ ${TERM_PROGRAM-} == "iTerm.app" || ${TERM_PROGRAM-} == "vscode" || ${TERM_PROGRAM-} == "Apple_Terminal" ]]; then
		# OSC 8 hyperlink sequence
		echo -e "Logs: \033]8;;file://${LOG_DIR}\033\\${LOG_DIR}\033]8;;\033\\" | tee -a "$MASTER_LOG"
	else
		echo "Logs saved to: $LOG_DIR" | tee -a "$MASTER_LOG"
	fi
}

# Send macOS notification when running under automation
send_automated_notification() {
	[[ ${AUTOMATED_RUN:-0} == "1" ]] || return 0

	local failed=0
	local missing=0
	if [[ ${#SUMMARY_RESULTS[@]} -gt 0 ]]; then
		for entry in "${SUMMARY_RESULTS[@]}"; do
			if [[ $entry == *"Failed"* ]]; then
				failed=$((failed + 1))
			elif [[ $entry == *"Missing"* ]]; then
				missing=$((missing + 1))
			fi
		done
	fi

	local title="Maintenance"
	local msg
	if [[ $failed -gt 0 ]]; then
		msg="Completed with ${failed} task error(s)"
	elif [[ $missing -gt 0 ]]; then
		msg="Completed with ${missing} missing task(s)"
	else
		msg="All tasks completed successfully"
	fi

	if command -v terminal-notifier >/dev/null 2>&1; then
		terminal-notifier -title "$title" -subtitle "$msg" -message "Maintenance run finished" -group "maintenance" 2>/dev/null || true
	elif command -v osascript >/dev/null 2>&1; then
		osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' -- "$msg" "$title" 2>/dev/null || true
	fi
}

# --- Execution Entry Point ---

if [[ $# -eq 1 ]]; then
	case "$1" in
	"weekly") run_weekly_maintenance ;;
	"monthly") run_monthly_maintenance ;;
	"health") run_script "health_check.sh" "critical" || true ;;
	"quick") run_script "quick_cleanup.sh" "cleanup" || true ;;
	*)
		print_help
		exit 1
		;;
	esac
else
	# Default
	run_weekly_maintenance
fi

# Generate error summary if script exists
if [[ -x "$SCRIPT_DIR/generate_error_summary.sh" ]]; then
	SUMMARY_FILE=$("$SCRIPT_DIR/generate_error_summary.sh" 2>/dev/null || echo "")
	if [[ -n $SUMMARY_FILE && -f $SUMMARY_FILE ]]; then
		echo "Error summary generated: $SUMMARY_FILE" | tee -a "$MASTER_LOG"
	fi
fi

print_summary
send_automated_notification

echo "=== Master Maintenance Run Completed: $(date) ===" | tee -a "$MASTER_LOG"

# Clean up old logs (Keep 10)
while IFS= read -r old_master; do
	[[ -n $old_master ]] || continue
	rm -f "$old_master" 2>/dev/null || true
done < <(find "$LOG_DIR" -maxdepth 1 -name "maintenance_master_*.log" -type f 2>/dev/null | sort -r | tail -n +11)

# Prune aged logs, including launchd .err/.out. This orchestrator does not source
# lib/common.sh, so prune_logs() was unreachable from any live script and .err
# files grew without bound.
#
# Age-based pruning is deliberately the only mechanism here. Size-based trimming of
# a log that launchd still holds open cannot be made safe from this script: a
# rewrite can drop lines appended mid-trim, and unlinking the pathname would leave
# the writer appending to an unlinked inode. Bounding a continuously-appended log
# needs writer coordination (log rotation with reopen), which is out of scope here.
# The 5 MB cap is therefore enforced by the writer's own rotation, not by us.
LOG_RETENTION_DAYS="${LOG_RETENTION_DAYS:-60}"
while IFS= read -r old_log; do
	[[ -n $old_log ]] || continue
	# Never unlink a log launchd still holds open: later writes would go to the
	# unlinked inode, hiding errors from generate_error_summary.sh and not
	# reclaiming space until the writer closes it.
	if command -v lsof >/dev/null 2>&1 && lsof -- "$old_log" >/dev/null 2>&1; then
		continue
	fi
	rm -f "$old_log" 2>/dev/null || true
done < <(find "$LOG_DIR" -type f \( -name "*.log" -o -name "*.err" -o -name "*.out" \) \
	-mtime +"$LOG_RETENTION_DAYS" 2>/dev/null)

# Exit non-zero if any task failed or was missing
if [[ ${#SUMMARY_RESULTS[@]} -gt 0 ]]; then
	for entry in "${SUMMARY_RESULTS[@]}"; do
		if [[ $entry == *"Failed"* || $entry == *"Missing"* ]]; then
			exit 1
		fi
	done
fi
exit 0
