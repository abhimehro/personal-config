#!/bin/bash

# Performance Optimizer - Fine-tune system performance and optimize resource usage
# Part of the enhanced maintenance automation system

set -euo pipefail

# Configuration
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$HOME/Library/Logs/maintenance"
PERFORMANCE_LOG="$LOG_DIR/performance_optimizer.log"
METRICS_DIR="$LOG_DIR/metrics"
CONFIG_DIR="$SCRIPT_DIR/../config"
PERF_CONFIG="$CONFIG_DIR/performance_config.json"

# shellcheck source=maintenance/lib/destructive_ops.sh
source "$SCRIPT_DIR/../lib/destructive_ops.sh"

# Load shared state-tracking library
if [[ -f "$SCRIPT_DIR/../lib/state.sh" ]]; then
	# shellcheck disable=SC1091
	source "$SCRIPT_DIR/../lib/state.sh"
fi

# -----------------------------------------------------------------------------
# Leave-alone exclusions
# These exclusions prevent launchd-driven relaunch loops, system instability,
# VM disruption, Spotlight interference, and audio dropouts when renice/kill/
# unload paths run under memory or CPU pressure.
# -----------------------------------------------------------------------------
if [[ -f "$SCRIPT_DIR/../lib/process_exclusions.sh" ]]; then
	# shellcheck disable=SC1091
	source "$SCRIPT_DIR/../lib/process_exclusions.sh"
else
	process_is_protected() { return 1; }
	service_label_is_protected() { return 1; }
fi

# Logging functions
log_message() {
	local level="$1"
	shift
	destructive_message "[$(date '+%Y-%m-%d %H:%M:%S')] [$level] $*"
}

log_info() { log_message "INFO" "$@"; }
log_warn() { log_message "WARN" "$@"; }
log_error() { log_message "ERROR" "$@"; }

# Floating-point helper. Prefer bc; fall back to awk when bc is absent
# (Linux/CI hosts). Expressions may include a leading "scale=N; " prefix
# (bc syntax); awk ignores that prefix.
# ASSUMES: expr is a trusted internal arithmetic string (never user input).
bc_float() {
	local expr="$1"
	local fallback="${2:-0}"
	if command -v bc >/dev/null 2>&1; then
		echo "$expr" | bc -l 2>/dev/null || echo "$fallback"
		return 0
	fi
	local cleaned="$expr"
	if [[ $cleaned == scale=*\;* ]]; then
		cleaned="${cleaned#*; }"
	fi
	# NOTE: awk printf keeps one decimal place to match historical bc scale=1 usage.
	awk -v fb="$fallback" "BEGIN {
		r = ($cleaned)
		if (r != r) { print fb; exit }
		printf \"%.1f\\n\", r
	}" 2>/dev/null || echo "$fallback"
}

# Boolean comparison via bc/awk; prints 1 or 0 for use in (( )).
# ASSUMES: left/right/op are trusted internal values.
bc_cmp() {
	local left="$1"
	local op="$2"
	local right="$3"
	if command -v bc >/dev/null 2>&1; then
		echo "$left $op $right" | bc -l 2>/dev/null || echo 0
		return 0
	fi
	awk -v l="$left" -v r="$right" -v op="$op" 'BEGIN {
		if (op == ">")  { print (l > r)  ? 1 : 0; exit }
		if (op == ">=") { print (l >= r) ? 1 : 0; exit }
		if (op == "<")  { print (l < r)  ? 1 : 0; exit }
		if (op == "<=") { print (l <= r) ? 1 : 0; exit }
		if (op == "==") { print (l == r) ? 1 : 0; exit }
		print 0
	}' 2>/dev/null || echo 0
}

# Accessible Spinner
spinner_wait() {
	local duration=$1
	local msg="${2:-Working}"

	if [[ -t 1 && -z ${CI-} ]]; then
		local i=1
		local sp="/-\|"
		local iterations
		iterations=$((duration * 10))
		local c=0

		(
			# A scoped EXIT handler restores the cursor even on Bash 3.2 (no BASHPID).
			trap 'tput cnorm 2>/dev/null || true; printf "\r\033[K"' EXIT
			trap 'exit 130' INT
			trap 'exit 143' TERM
			tput civis 2>/dev/null || true

			while [[ $c -lt $iterations ]]; do
				printf "\r\033[0;34m[%c]\033[0m %s..." "${sp:i++%${#sp}:1}" "$msg"
				sleep 0.1
				c=$((c + 1))
			done
		)
	else
		# Fallback for non-TTY environments (CI, screen readers)
		log_info "$msg (waiting ${duration}s)..."
		sleep "$duration"
	fi
}

# Initialize performance configuration if it doesn't exist
init_performance_config() {
	if [[ ! -f $PERF_CONFIG ]]; then
		log_info "Creating performance configuration file"
		cat >"$PERF_CONFIG" <<EOF
{
    "cpu_optimization": {
        "enabled": true,
        "max_background_processes": 50,
        "nice_level": 10,
        "cpu_threshold": 80
    },
    "memory_optimization": {
        "enabled": true,
        "swap_usage_threshold": 50,
        "memory_pressure_threshold": 75,
        "purge_inactive_memory": true
    },
    "disk_optimization": {
        "enabled": true,
        "trim_ssd": true,
        "spotlight_optimization": true,
        "cache_cleanup": true
    },
    "network_optimization": {
        "enabled": true,
        "dns_cache_flush": true,
        "tcp_optimization": true
    },
    "application_optimization": {
        "enabled": true,
        "kill_zombie_processes": true,
        "optimize_launch_agents": true,
        "cleanup_temp_files": true
    }
}
EOF
	fi
}

# Helper: return 0 if any directory in the list has been modified since the
# last run for the given state key. Respects FORCE_RUN=1.
any_dir_modified() {
	local state_name="$1"
	shift
	local dir
	for dir in "$@"; do
		if [[ -e $dir ]] && is_modified_since_last_run "$dir" "$state_name"; then
			return 0
		fi
	done
	return 1
}

# CPU optimization functions
optimize_cpu_usage() {
	log_info "Starting CPU optimization..."

	# Get current CPU load
	local cpu_load
	cpu_load=$(uptime | awk '{print $(NF-2)}' | tr -d ',')
	local cpu_count
	cpu_count=$(sysctl -n hw.ncpu)
	local cpu_percent
	cpu_percent=$(bc_float "scale=1; $cpu_load / $cpu_count * 100" "0")

	log_info "Current CPU load: ${cpu_percent}%"

	# If CPU load is high, optimize background processes
	if (($(bc_cmp "$cpu_percent" ">" "70"))); then
		log_info "High CPU load detected, optimizing background processes"

		# Reduce priority of non-essential USER helper processes only.
		# LEAVE ALONE: never renice mds/mds_stores/mdworker/core OS/audio/VM.
		# (Previously this path reniced Spotlight workers and could interfere
		# with active indexing under RAM pressure.)
		local background_procs=""
		local pid nice comm
		while read -r pid nice comm; do
			[[ -n ${pid-} ]] || continue
			[[ ${nice-} == 0 ]] || continue
			case ${comm-} in
			kernel_task | launchd | WindowServer | loginwindow | coreaudiod | mds | mds_stores | mdworker | mdworker_shared)
				continue
				;;
			esac
			# Only candidate user helpers / Electron-family; final gate is process_is_protected.
			case ${comm-} in
			*Helper* | *Agent* | *chrome* | *Chrome* | *Electron* | *Slack* | *Discord* | *Teams* | *Spotify* | *node*)
				background_procs+="${pid} "
				;;
			esac
		done < <(ps -eo pid=,nice=,comm= 2>/dev/null || true)

		if [[ -n $background_procs ]]; then
			for pid in $background_procs; do
				if [[ -n $pid ]] && ! process_is_protected "$pid"; then
					renice 15 "$pid" >/dev/null 2>&1 || true
					log_info "Reduced priority for unprotected process $pid"
				elif [[ -n $pid ]]; then
					log_info "Skipped renice for protected process $pid"
				fi
			done
		fi

		# Throttle CPU-intensive maintenance tasks
		export MAINTENANCE_CPU_THROTTLE=1
		log_info "CPU throttling enabled for maintenance tasks"
	fi

	log_info "CPU optimization completed"
}

# Memory optimization functions
optimize_memory_usage() {
	log_info "Starting memory optimization..."

	# Get memory statistics
	local pages_free pages_inactive pages_speculative page_size
	read -r pages_free pages_inactive pages_speculative page_size <<<"$(vm_stat | awk '
		/page size of/ { size = $8 }
		/Pages free:/ { free = $3; sub(/\./, "", free) }
		/Pages inactive:/ { inactive = $3; sub(/\./, "", inactive) }
		/Pages speculative:/ { spec = $3; sub(/\./, "", spec) }
		END { print free, inactive, spec, size }')"

	# Calculate available memory percentage
	local total_memory available_memory memory_percent
	total_memory=$(sysctl -n hw.memsize)
	available_memory=$(((pages_free + pages_inactive + pages_speculative) * page_size))
	memory_percent=$(bc_float "scale=1; $available_memory / $total_memory * 100" "100")

	log_info "Available memory: ${memory_percent}%"

	# If memory is low, perform cleanup
	if (($(bc_cmp "$memory_percent" "<" "20"))); then
		log_info "Low memory detected, performing memory cleanup"

		# Purge inactive memory
		# SAFETY: Disabled to prevent system thrashing under high load
		# sudo purge >/dev/null 2>&1 || true
		log_info "Skipping memory purge (safety override)"

		# Clear various caches
		sudo -n dscacheutil -flushcache >/dev/null 2>&1 || log_warn "Skipping DNS cache flush (non-interactive sudo unavailable or command failed)"
		log_info "Cleared DNS cache"

		# Identify memory-heavy processes for diagnostics only.
		# LEAVE ALONE: never auto-terminate protected processes; even browser
		# helpers are reported rather than killed (avoids data loss + relaunch).
		local memory_hogs
		memory_hogs=$(ps -axo pid,rss,comm | sort -k2 -nr | head -20 | awk '$2 > 100000 {print $1}' || true)

		if [[ -n $memory_hogs ]]; then
			echo "$memory_hogs" | head -5 | while read -r pid; do
				if [[ -n $pid ]]; then
					local proc_name proc_args
					proc_name=$(ps -p "$pid" -o comm= 2>/dev/null || echo "unknown")
					proc_args=$(ps -p "$pid" -o args= 2>/dev/null || echo "")
					if process_is_protected "$pid" "$proc_name" "$proc_args"; then
						log_info "High memory PROTECTED process (leave alone): $proc_name (PID: $pid)"
						continue
					fi
					log_info "High memory user process detected: $proc_name (PID: $pid) - skipping automatic termination"
				fi
			done
		fi
	fi

	log_info "Memory optimization completed"
}

# Disk optimization functions
optimize_disk_usage() {
	log_info "Starting disk optimization..."

	# Get disk usage
	local disk_usage
	disk_usage=$(df -h / | tail -1 | awk '{print $5}' | tr -d '%')
	log_info "Current disk usage: ${disk_usage}%"

	# Trim SSD if usage is high
	if [[ $disk_usage -gt 80 ]]; then
		log_info "High disk usage detected, performing optimization"

		# Run first aid on disk
		# SAFETY: Disabled to prevent filesystem locking
		# diskutil verifyVolume / >/dev/null 2>&1 || true

		# Clean up system caches
		local cache_dirs=(
			"$HOME/Library/Caches"
			"/Library/Caches"
			"/System/Library/Caches"
			"$HOME/Library/Logs"
			"/var/log"
			"$HOME/.Trash"
		)

		if any_dir_modified "performance_optimizer_cache" "${cache_dirs[@]}"; then
			for cache_dir in "${cache_dirs[@]}"; do
				if [[ -d $cache_dir ]]; then
					local cache_size_before
					cache_size_before=$(du -sm "$cache_dir" 2>/dev/null | awk '{print $1}' || echo "0")

					destructive_find_delete "$cache_dir" -type f -mtime +7 >/dev/null
					if destructive_is_dry_run; then
						continue
					fi

					local cache_size_after
					cache_size_after=$(du -sm "$cache_dir" 2>/dev/null | awk '{print $1}' || echo "0")
					local freed
					freed=$((cache_size_before - cache_size_after))

					if [[ $freed -gt 0 ]]; then
						log_info "Cleaned $cache_dir: freed ${freed}MB"
					fi
				fi
			done
			state_set_last_run "performance_optimizer_cache"
		else
			log_info "Cache directories unchanged; skipping disk cache cleanup"
		fi
	fi

	if destructive_is_dry_run; then
		return 0
	fi

	# Optimize Spotlight indexing
	local spotlight_status
	spotlight_status=$(mdutil -s / | grep "Indexing enabled" || true)
	if [[ $spotlight_status == *"enabled"* ]]; then
		# Exclude common development directories from Spotlight
		local exclude_dirs=(
			"$HOME/node_modules"
			"$HOME/.npm"
			"$HOME/.cache"
			"$HOME/Library/Developer"
			"$HOME/Documents/dev/*/node_modules"
		)

		for exclude_dir in "${exclude_dirs[@]}"; do
			if [[ -d $exclude_dir ]]; then
				mdutil -i off "$exclude_dir" >/dev/null 2>&1 || true
			fi
		done

		log_info "Optimized Spotlight indexing exclusions"
	fi

	log_info "Disk optimization completed"
}

# Network optimization functions
optimize_network() {
	log_info "Starting network optimization..."

	# Flush DNS cache for better performance
	if ! sudo -n dscacheutil -flushcache >/dev/null 2>&1 || ! sudo -n killall -HUP mDNSResponder >/dev/null 2>&1; then
		log_warn "Could not fully refresh DNS caches without prompting"
	else
		log_info "DNS cache flushed"
	fi

	# Test network connectivity and latency
	local ping_result
	ping_result=$(ping -c 3 8.8.8.8 2>/dev/null | tail -1 | awk -F '/' '{print $5}' | cut -d. -f1 || echo "999")

	if [[ $ping_result -gt 100 ]]; then
		log_warn "High network latency detected: ${ping_result}ms"

		# Reset network interfaces if latency is very high
		if [[ $ping_result -gt 500 ]]; then
			log_info "High latency detected but skipping interface reset (safety override)"
			# sudo ifconfig en0 down && sudo ifconfig en0 up >/dev/null 2>&1 || true
		fi
	else
		log_info "Network latency: ${ping_result}ms (good)"
	fi

	log_info "Network optimization completed"
}

# Application optimization functions
optimize_applications() {
	log_info "Starting application optimization..."

	# Kill zombie processes (still respect leave-alone PIDs if mis-reported)
	local zombies
	zombies=$(ps aux | awk '$8 ~ /^Z/ {print $2}')
	if [[ -n $zombies ]]; then
		echo "$zombies" | while read -r pid; do
			if [[ -n $pid ]] && ! process_is_protected "$pid"; then
				if destructive_is_dry_run; then
					log_info "[DRY RUN] Would signal zombie process $pid"
				elif kill -TERM "$pid" >/dev/null 2>&1; then
					log_info "Signaled zombie process $pid"
				fi
			elif [[ -n $pid ]]; then
				log_info "Skipped protected zombie candidate $pid"
			fi
		done
	fi

	# Optimize launch agents and daemons
	# LEAVE ALONE: never unload apple/system/ReportCrash/audio/VM/VPN agents.
	local inactive_agents
	inactive_agents=$(launchctl list | grep -E "^-.*\.(plist|agent)" | awk '{print $3}' || true)

	if [[ -n $inactive_agents ]]; then
		echo "$inactive_agents" | while read -r agent; do
			if [[ -z $agent ]]; then
				continue
			fi
			if service_label_is_protected "$agent" || [[ $agent == *"apple"* || $agent == *"system"* || $agent == com.apple.* ]]; then
				log_info "Skipped unload for protected/inactive system agent: $agent"
				continue
			fi
			# Extra guard: cloud sync / File Provider / VPN agents
			case $agent in
			*proton* | *Proton* | *OneDrive* | *GoogleDrive* | *fileprovider* | *FileProvider* | *windscribe* | *Windscribe* | *1password* | *1Password*)
				log_info "Skipped unload for cloud/VPN agent: $agent"
				continue
				;;
			esac
			# Only unload non-system agents that are inactive
			if [[ ${DRY_RUN:-0} == 1 ]]; then
				log_info "[DRY RUN] Would unload inactive agent: $agent"
			else
				launchctl unload "$agent" >/dev/null 2>&1 || true
				log_info "Unloaded inactive agent: $agent"
			fi
		done
	fi

	# Clean temporary files
	local temp_dirs=(
		"/tmp"
		"$HOME/tmp"
		"$HOME/.tmp"
		"/var/tmp"
	)

	if any_dir_modified "performance_optimizer_temp" "${temp_dirs[@]}"; then
		for temp_dir in "${temp_dirs[@]}"; do
			if [[ -d $temp_dir ]]; then
				destructive_find_delete "$temp_dir" -type f -mtime +1 >/dev/null
			fi
		done
		state_set_last_run "performance_optimizer_temp"
	else
		log_info "Temp directories unchanged; skipping temp file cleanup"
	fi

	log_info "Application optimization completed"
}

# Resource monitoring
monitor_resources() {
	local monitor_duration="${1:-60}" # Default 1 minute
	log_info "Starting resource monitoring for $monitor_duration seconds..."

	local monitor_file
	monitor_file="$METRICS_DIR/resource_monitor_$(date +%Y%m%d_%H%M%S).log"
	local start_time end_time
	start_time=$(date +%s)
	end_time=$((start_time + monitor_duration))

	echo "Resource Monitoring Started: $(date)" >"$monitor_file"
	echo "Duration: $monitor_duration seconds" >>"$monitor_file"
	echo "----------------------------------------" >>"$monitor_file"

	while [[ $(date +%s) -lt $end_time ]]; do
		local timestamp cpu_load memory_free disk_usage
		timestamp=$(date '+%H:%M:%S')
		cpu_load=$(uptime | awk '{print $(NF-2)}' | tr -d ',')
		memory_free=$(vm_stat | grep "Pages free" | awk '{print $3}' | tr -d '.')
		disk_usage=$(df / | tail -1 | awk '{print $5}' | tr -d '%')

		echo "$timestamp CPU:$cpu_load MEM_FREE:$memory_free DISK:${disk_usage}%" >>"$monitor_file"
		sleep 5
	done

	echo "----------------------------------------" >>"$monitor_file"
	echo "Resource Monitoring Completed: $(date)" >>"$monitor_file"
	log_info "Resource monitoring completed, results saved to $monitor_file"
}

# Performance benchmark
run_benchmark() {
	log_info "Running performance benchmark..."

	local benchmark_file
	benchmark_file="$METRICS_DIR/performance_benchmark_$(date +%Y%m%d_%H%M%S).log"

	echo "Performance Benchmark - $(date)" >"$benchmark_file"
	echo "================================" >>"$benchmark_file"

	# CPU benchmark
	log_info "Running CPU benchmark..."
	local cpu_start cpu_end cpu_time
	cpu_start=$(date +%s.%3N)
	yes >/dev/null &
	local cpu_pid=$!
	spinner_wait 10 "Benchmarking CPU"
	kill $cpu_pid >/dev/null 2>&1
	cpu_end=$(date +%s.%3N)
	cpu_time=$(bc_float "scale=3; $cpu_end - $cpu_start" "0")
	echo "CPU Test: ${cpu_time}s" >>"$benchmark_file"

	# Memory benchmark
	log_info "Running memory benchmark..."
	# Simple memory allocation test
	python3 -c "
import time
start = time.time()
data = [i for i in range(1000000)]
del data
print(f'Memory allocation test: {time.time() - start:.3f}s')
" >>"$benchmark_file" 2>/dev/null || echo "Memory Test: N/A (Python not available)" >>"$benchmark_file"

	# Disk I/O benchmark
	log_info "Running disk I/O benchmark..."
	local io_start io_end io_time
	# SECURITY: Use mktemp to prevent insecure predictable temporary files (CWE-377)
	local io_test_file
	io_test_file="$(mktemp -t 'benchmark_test.XXXXXX')"
	io_start=$(date +%s.%3N)
	dd if=/dev/zero of="$io_test_file" bs=1024 count=10240 2>/dev/null
	sync
	io_end=$(date +%s.%3N)
	rm -f "$io_test_file"
	io_time=$(bc_float "scale=3; $io_end - $io_start" "0")
	echo "Disk I/O Test: ${io_time}s" >>"$benchmark_file"

	log_info "Performance benchmark completed, results saved to $benchmark_file"
}

# Generate performance report
generate_performance_report() {
	log_info "Generating performance report..."

	local report_file
	report_file="$SCRIPT_DIR/../reports/performance_report_$(date +%Y%m%d).html"
	mkdir -p "$(dirname "$report_file")"

	# Get system information
	local system_info cpu_info memory_info disk_info
	system_info=$(system_profiler SPSoftwareDataType | grep "System Version" | awk -F: '{print $2}' | xargs)
	cpu_info=$(sysctl -n machdep.cpu.brand_string)
	memory_info=$(bc_float "$(sysctl -n hw.memsize) / 1024 / 1024 / 1024" "0") # GB
	disk_info=$(df -h / | tail -1 | awk '{print $2}')

	cat >"$report_file" <<EOF
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Performance Report - $(date +%Y-%m-%d)</title>
    <style>
        body { font-family: Arial, sans-serif; margin: 20px; }
        .skip-link { position: absolute; top: -40px; left: 0; background: #000; color: white; padding: 8px; z-index: 100; text-decoration: none; transition: top 0.2s; }
        .skip-link:focus { top: 0; outline: 3px solid #007bff; outline-offset: 2px; }
        .header { background-color: #f0f0f0; padding: 10px; border-radius: 5px; }
        .section { margin: 20px 0; padding: 15px; border: 1px solid #ccc; border-radius: 5px; }
        dl.metric-list { margin: 0; padding: 0; display: grid; grid-template-columns: auto 1fr; gap: 5px 8px; }
        .metric { font-weight: bold; }
        dd { margin: 0; }
        .good { color: #1E7E34; } /* WCAG AA accessible */
        .warning { color: #B45309; } /* WCAG AA accessible */
        .critical { color: #DC2626; } /* WCAG AA accessible */
        table { border-collapse: collapse; width: 100%; }
        th, td { border: 1px solid #ccc; padding: 8px; text-align: left; }
        th { background-color: #f0f0f0; }
        .table-container { overflow-x: auto; }
    </style>
</head>
<body>
    <a href="#main-content" class="skip-link">Skip to main content</a>
    <header class="header">
        <h1><span aria-hidden="true">🚀</span> Performance Report</h1>
        <p>Generated: $(date)</p>
    </header>
    
    <main id="main-content">
    <section class="section" aria-labelledby="sys-info-heading" role="region">
        <h2 id="sys-info-heading"><span aria-hidden="true">💻</span> System Information</h2>
        <dl class="metric-list">
            <dt class="metric"><strong>System:</strong></dt><dd>$system_info</dd>
            <dt class="metric"><strong>CPU:</strong></dt><dd>$cpu_info</dd>
            <dt class="metric"><strong>Memory:</strong></dt><dd>${memory_info} GB</dd>
            <dt class="metric"><strong>Disk:</strong></dt><dd>$disk_info</dd>
        </dl>
    </section>
    
    <section class="section" aria-labelledby="perf-metrics-heading" role="region">
        <h2 id="perf-metrics-heading"><span aria-hidden="true">📊</span> Current Performance Metrics</h2>
        <div class="table-container" tabindex="0" role="group" aria-label="Data table">
            <table aria-label="Performance Metrics">
                <tr><th scope="col">Metric</th><th scope="col">Value</th><th scope="col">Status</th></tr>
EOF

	# Add current metrics
	local cpu_load memory_usage disk_usage
	cpu_load=$(uptime | awk '{print $(NF-2)}' | tr -d ',')
	memory_usage=$(vm_stat | grep "Pages free" | awk '{print $3}' | tr -d '.' | head -1)
	disk_usage=$(df / | tail -1 | awk '{print $5}' | tr -d '%')

	# Determine status colors
	local cpu_status="good"
	[[ $(bc_cmp "$cpu_load" ">" "2") == "1" ]] && cpu_status="warning"
	[[ $(bc_cmp "$cpu_load" ">" "4") == "1" ]] && cpu_status="critical"

	local disk_status="good"
	[[ $disk_usage -gt 70 ]] && disk_status="warning"
	[[ $disk_usage -gt 90 ]] && disk_status="critical"

	cat >>"$report_file" <<EOF
                <tr><th scope="row">CPU Load</th><td><meter aria-label="CPU Load" min="0" max="8" low="2" high="4" optimum="1" value="$cpu_load">$cpu_load</meter></td><td class="$cpu_status">$(echo $cpu_status | tr '[:lower:]' '[:upper:]')</td></tr>
                <tr><th scope="row">Memory Free Pages</th><td>$memory_usage</td><td class="good">GOOD</td></tr>
                <tr><th scope="row">Disk Usage</th><td><meter aria-label="Disk Usage" min="0" max="100" low="70" high="90" optimum="50" value="${disk_usage}">${disk_usage}%</meter></td><td class="$disk_status">$(echo "$disk_status" | tr '[:lower:]' '[:upper:]')</td></tr>
            </table>
        </div>
    </section>
    
    <section class="section" aria-labelledby="opt-recs-heading" role="region">
        <h2 id="opt-recs-heading"><span aria-hidden="true">💡</span> Optimization Recommendations</h2>
        <ul aria-labelledby="opt-recs-heading">
EOF

	# Add recommendations based on current state
	local has_recs=false
	if [[ $(bc_cmp "$cpu_load" ">" "2") == "1" ]]; then
		echo "            <li>Consider reducing CPU-intensive background tasks</li>" >>"$report_file"
		has_recs=true
	fi
	if [[ $disk_usage -gt 80 ]]; then
		echo "            <li>Disk usage is high - consider cleaning up old files</li>" >>"$report_file"
		has_recs=true
	fi
	if [[ $disk_usage -le 60 ]]; then
		echo "            <li>Disk usage is optimal</li>" >>"$report_file"
		has_recs=true
	fi

	if [[ $has_recs == false ]]; then
		echo '            <li class="empty-state" style="color: #155724; background-color: #d4edda; border-color: #c3e6cb; padding: 15px; border-radius: 4px; display: flex; align-items: center; gap: 10px;"><span aria-hidden="true" style="font-size: 1.2em;">✅</span> <span role="status">System is running smoothly. No specific recommendations at this time. Run <kbd style="background: #eee; padding: 2px 6px; border-radius: 4px; font-family: monospace; border: 1px solid #ccc; color: #333; font-size: 0.9em;">maintenance/bin/performance_optimizer.sh optimize</kbd> to run a comprehensive performance optimization.</span></li>' >>"$report_file"
	fi

	cat >>"$report_file" <<EOF
        </ul>
    </section>
    
    <section class="section" aria-labelledby="recent-opts-heading" role="region">
        <h2 id="recent-opts-heading"><span aria-hidden="true">🔄</span> Recent Optimizations</h2>
EOF

	local last_run
	last_run=$(tail -1 "$PERFORMANCE_LOG" 2>/dev/null || echo "")
	if [[ -z $last_run ]]; then
		cat >>"$report_file" <<EOF
        <div class="empty-state" style="display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 40px 20px; color: #6c757d; text-align: center;">
            <div class="icon" aria-hidden="true" style="font-size: 3em; margin-bottom: 15px; opacity: 0.5;">&#x1F552;</div>
            <div role="status">
                <p style="margin: 0; font-size: 1.1em;">No recent optimizations recorded.</p>
                <p style="margin-top: 10px; font-size: 0.9em;">Run <kbd style="background: #eee; padding: 2px 6px; border-radius: 4px; font-family: monospace; border: 1px solid #ccc; color: #333; font-size: 0.9em;">maintenance/bin/performance_optimizer.sh optimize</kbd> to record optimizations.</p>
            </div>
        </div>
    </section>
EOF
	else
		cat >>"$report_file" <<EOF
        <p>Last optimization run: ${last_run}</p>
    </section>
EOF
	fi

	cat >>"$report_file" <<EOF
    </main>
</body>
</html>
EOF

	log_info "Performance report generated: $report_file"
}

# Main execution
main() {
	local arg args=()
	for arg in "$@"; do
		case "$arg" in
		--force) export FORCE_RUN=1 ;;
		--dry-run | -n) DRY_RUN=1 ;;
		*) args+=("$arg") ;;
		esac
	done
	set -- "${args[@]:-}"
	local action="${1:-help}"
	destructive_normalize_dry_run
	if destructive_is_dry_run && [[ $action != help ]]; then
		case "$action" in
		optimize)
			optimize_disk_usage
			optimize_applications
			;;
		disk) optimize_disk_usage ;;
		apps) optimize_applications ;;
		cpu | memory | network | monitor | benchmark | report | status)
			destructive_dry_run_log "Skipping $action; only disk and application cleanup are scanned in preview"
			;;
		*)
			printf 'Error: unknown action: %q\n' "$action" >&2
			return 2
			;;
		esac
		log_info "Preview complete; no changes made"
		return 0
	fi

	if [[ $action != help ]]; then
		destructive_setup_logging "$PERFORMANCE_LOG"
		mkdir -p "$METRICS_DIR" "$CONFIG_DIR"
		init_performance_config
	fi

	case "$action" in
	"optimize")
		log_info "Starting comprehensive performance optimization"
		optimize_cpu_usage
		optimize_memory_usage
		optimize_disk_usage
		optimize_network
		optimize_applications
		log_info "Performance optimization completed"

		# Send notification if available
		if command -v "$SCRIPT_DIR/smart_notifier.sh" >/dev/null 2>&1; then
			"$SCRIPT_DIR/smart_notifier.sh" send_notification "success" \
				"Performance Optimization Completed" \
				"System performance has been optimized"
		fi
		;;
	"cpu")
		optimize_cpu_usage
		;;
	"memory")
		optimize_memory_usage
		;;
	"disk")
		optimize_disk_usage
		;;
	"network")
		optimize_network
		;;
	"apps")
		optimize_applications
		;;
	"monitor")
		monitor_resources "${2:-60}"
		;;
	"benchmark")
		run_benchmark
		;;
	"report")
		generate_performance_report
		;;
	"status")
		log_info "Current System Status:"
		log_info "CPU Load: $(uptime | awk '{print $(NF-2)}' | tr -d ',')"
		log_info "Memory Free: $(vm_stat | grep 'Pages free' | awk '{print $3}' | tr -d '.') pages"
		log_info "Disk Usage: $(df / | tail -1 | awk '{print $5}')"
		log_info "Active Processes: $(ps aux | wc -l)"
		;;
	"help")
		cat <<EOF
Performance Optimizer - System performance and resource optimization

Usage: $0 <action> [arguments] [--dry-run]

Actions:
  optimize          - Run comprehensive performance optimization
  cpu              - Optimize CPU usage only
  memory           - Optimize memory usage only
  disk             - Optimize disk usage only
  network          - Optimize network performance only
  apps             - Optimize applications only
  monitor [time]   - Monitor resources for specified seconds (default: 60)
  benchmark        - Run performance benchmark tests
  report           - Generate HTML performance report
  status           - Show current system status
  help             - Show this help message

Examples:
  $0 optimize                    # Full system optimization
  $0 monitor 300                 # Monitor for 5 minutes
  $0 benchmark                   # Run performance tests
  $0 report                      # Generate performance report
EOF
		;;
	*)
		log_error "Unknown action: $action"
		log_error "Use '$0 help' for usage information"
		exit 1
		;;
	esac
}

# Execute main function only when run directly, not when sourced
if [[ ${BASH_SOURCE[0]} == "${0}" ]]; then
	main "$@"
fi
