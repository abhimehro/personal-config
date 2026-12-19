#!/usr/bin/env bash

export HOME="${HOME:-/Users/speedybee}"

# Self-contained Node.js maintenance script
set -euo pipefail

# Load config
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=maintenance/lib/foreground_timeout.sh
source "$SCRIPT_DIR/../lib/foreground_timeout.sh"
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$SCRIPT_DIR/../lib/destructive_ops.sh"
destructive_parse_preview_args "$@"
destructive_capture_dry_run_override
# shellcheck source=maintenance/lib/config.sh
source "$SCRIPT_DIR/../lib/config.sh" || exit 1
maintenance_load_config "$SCRIPT_DIR/../conf/config.env" || exit 1
destructive_restore_dry_run_override

# Configuration
LOG_DIR="$HOME/Library/Logs/maintenance"
destructive_setup_logging "$LOG_DIR/node_maintenance.log"

# Basic logging
log_info() {
	local ts
	ts="$(date '+%Y-%m-%d %H:%M:%S')"
	destructive_message "$ts [INFO] [node_maintenance] $*"
}

log_warn() {
	local ts
	ts="$(date '+%Y-%m-%d %H:%M:%S')"
	destructive_message "$ts [WARNING] [node_maintenance] $*"
}

# Prune the walk at node_modules so nested dependencies are not selected.
clean_node_modules() {
	[[ -n ${REPO_SEARCH_PATHS-} && ${NODE_MODULES_MAX_GB:-0} -gt 0 ]] || return 0
	local search_path node_modules_dir size_kb size_gb
	local age_days="${NODE_MODULES_MAX_AGE_DAYS:-90}"
	local -a search_paths
	IFS=' ' read -ra search_paths <<<"$REPO_SEARCH_PATHS"
	for search_path in "${search_paths[@]}"; do
		[[ -d $search_path ]] || continue
		while IFS= read -r -d '' node_modules_dir; do
			[[ -f $node_modules_dir/../package.json ]] || continue
			size_kb=$(du -sk "$node_modules_dir" 2>/dev/null | cut -f1) || continue
			[[ $size_kb =~ ^[0-9]+$ ]] || continue
			size_gb=$((size_kb / 1024 / 1024))
			if ((size_gb > NODE_MODULES_MAX_GB)) && destructive_tree_is_stale "$node_modules_dir" "$age_days"; then
				destructive_rm_rf "$node_modules_dir" || true
			fi
		done < <(find "$search_path" -name node_modules -type d -prune -mtime +"$age_days" -print0 2>/dev/null)
	done
}

if destructive_is_dry_run; then
	destructive_dry_run_log "Would verify/clean npm cache; skipping package and toolchain updates"
	clean_node_modules
	exit 0
fi

log_info "Node.js maintenance started"

# Check if Node.js and npm are available
if ! command -v node >/dev/null 2>&1; then
	log_warn "Node.js not found, skipping Node.js maintenance"
	exit 0
fi

if ! command -v npm >/dev/null 2>&1; then
	log_warn "npm not found, skipping Node.js maintenance"
	exit 0
fi

UPDATES_MADE=0

# Log versions
NODE_VERSION=$(node --version 2>/dev/null || echo "unknown")
NPM_VERSION=$(npm --version 2>/dev/null || echo "unknown")
log_info "Node.js version: $NODE_VERSION"
log_info "npm version: $NPM_VERSION"

# Update npm itself first
if [[ ${UPDATE_NODE_GLOBAL:-1} == "1" ]]; then
	log_info "Updating npm to latest version..."

	CURRENT_NPM=$(npm --version 2>/dev/null)
	if npm install -g npm@latest 2>&1 | tee -a "$LOG_DIR/node_maintenance.log"; then
		NEW_NPM=$(npm --version 2>/dev/null)
		if [[ $CURRENT_NPM != "$NEW_NPM" ]]; then
			log_info "npm updated from $CURRENT_NPM to $NEW_NPM"
			UPDATES_MADE=1
		else
			log_info "npm already at latest version: $CURRENT_NPM"
		fi
	else
		log_warn "npm self-update failed"
	fi
fi

# Check for outdated global packages
log_info "Checking for outdated global packages..."
OUTDATED_OUTPUT=$(npm -g outdated --parseable 2>/dev/null || true)
if [[ -n $OUTDATED_OUTPUT ]]; then
	OUTDATED_COUNT=$(echo "$OUTDATED_OUTPUT" | wc -l | tr -d ' ')
	log_info "Found ${OUTDATED_COUNT} outdated global packages"

	# Show the outdated packages
	if npm -g outdated 2>/dev/null | tee -a "$LOG_DIR/node_maintenance.log"; then
		log_info "Outdated packages listed above"
	fi

	if [[ ${UPDATE_NODE_GLOBAL:-1} == "1" ]]; then
		log_info "Updating global packages..."
		was_gitnexus_rc=0
		if npm list -g gitnexus 2>/dev/null | grep -Eq '1\.6\.13-rc|@rc'; then
			was_gitnexus_rc=1
		fi
		if npm -g update 2>&1 | tee -a "$LOG_DIR/node_maintenance.log"; then
			log_info "Successfully updated ${OUTDATED_COUNT} global packages"
			UPDATES_MADE=1
		else
			log_warn "Global package update encountered issues"
		fi
		if [[ $was_gitnexus_rc -eq 1 ]]; then
			log_info "Preserving gitnexus release candidate..."
			npm install --ignore-scripts -g gitnexus@1.6.13-rc.38 2>&1 | tee -a "$LOG_DIR/node_maintenance.log" || true
		fi
	else
		log_info "Global package updates disabled (UPDATE_NODE_GLOBAL=0)"
	fi
else
	log_info "All global packages are up to date"
fi

# Verify and clean npm cache
log_info "Verifying npm cache..."
if npm cache verify 2>&1 | tee -a "$LOG_DIR/node_maintenance.log"; then
	log_info "npm cache is clean"
else
	log_warn "npm cache issues detected, cleaning..."
	if npm cache clean --force 2>&1 | tee -a "$LOG_DIR/node_maintenance.log"; then
		log_info "npm cache cleaned successfully"
	else
		log_warn "Cache cleanup failed"
	fi
fi

clean_node_modules

# Set up package manager toolchains if corepack is available
if command -v corepack >/dev/null 2>&1; then
	log_info "Checking package manager toolchains with corepack..."

	# Use timeout to prevent hanging
	if maintenance_foreground_timeout 30 corepack enable 2>/dev/null; then
		log_info "Corepack enabled successfully"

		# Log available package manager versions with timeout
		if command -v yarn >/dev/null 2>&1; then
			YARN_VER=$(maintenance_foreground_timeout 10 yarn --version 2>/dev/null || echo "not available")
			log_info "Yarn: $YARN_VER"
		fi

		if command -v pnpm >/dev/null 2>&1; then
			PNPM_VER=$(maintenance_foreground_timeout 10 pnpm --version 2>/dev/null || echo "not available")
			log_info "pnpm: $PNPM_VER"
		fi
	else
		log_info "Corepack not available or timed out"
	fi
else
	# Node 25+ no longer bundles corepack, so this is a PATH/availability condition,
	# not a version problem. The old message claimed "Node.js 16+ required" while
	# running on Node v26.
	log_info "Corepack not found on PATH (not bundled with Node ${NODE_VERSION:-$(node --version 2>/dev/null || echo 'unknown')}); skipping toolchain setup"
fi

# Security audit (non-blocking, with timeout)
log_info "Running npm security audit..."
if maintenance_foreground_timeout 60 npm audit --audit-level=moderate 2>/dev/null >/dev/null; then
	log_info "No moderate+ security vulnerabilities found"
else
	log_warn "Security audit found issues or timed out. Consider running 'npm audit' manually if needed."
fi

# Final status
if [[ $UPDATES_MADE -gt 0 ]]; then
	STATUS_MSG="Updates applied - Node: $NODE_VERSION, npm: $(npm --version 2>/dev/null)"
else
	STATUS_MSG="All up to date - Node: $NODE_VERSION, npm: $(npm --version 2>/dev/null)"
fi

# Notification
if command -v terminal-notifier >/dev/null 2>&1; then
	if [[ $UPDATES_MADE -gt 0 ]]; then
		# Updates applied - provide actionable notification
		terminal-notifier -title "Node.js Maintenance" \
			-subtitle "$UPDATES_MADE update(s) applied" \
			-message "Node: $NODE_VERSION | Click for details" \
			-group "maintenance" \
			-execute "$HOME/Library/Maintenance/bin/view_logs.sh node_maintenance" 2>/dev/null || true
	else
		# No updates - simple notification
		terminal-notifier -title "Node.js Maintenance" \
			-subtitle "All up to date" \
			-message "Node: $NODE_VERSION" \
			-group "maintenance" 2>/dev/null || true
	fi
elif command -v osascript >/dev/null 2>&1; then
	# Fallback to osascript
	osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' -- "$STATUS_MSG" "Node.js Maintenance" 2>/dev/null || true
fi

log_info "Node.js maintenance complete: $STATUS_MSG"
echo "Node.js maintenance completed successfully!"
