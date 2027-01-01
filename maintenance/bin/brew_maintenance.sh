#!/usr/bin/env bash

# Self-contained Homebrew maintenance script with comprehensive cask updates
set -euo pipefail
# Ensure HOME is set in launchd environment (which lacks login shell context)
export HOME=${HOME:-/Users/speedybee}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$SCRIPT_DIR/../lib/destructive_ops.sh"
destructive_parse_preview_args "$@"
destructive_capture_dry_run_override
# shellcheck source=maintenance/lib/config.sh
source "$SCRIPT_DIR/../lib/config.sh" || exit 1
maintenance_load_config "$SCRIPT_DIR/../conf/config.env" || exit 1
destructive_restore_dry_run_override
if destructive_is_dry_run; then
	destructive_dry_run_log "Would check the Caskroom for leftovers and run brew cleanup and autoremove; skipping updates and service restarts"
	exit 0
fi

# Configuration
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
destructive_setup_logging "$LOG_DIR/brew_maintenance.log"

free_disk_mb() {
	if [[ -n ${BREW_FREE_DISK_MB_OVERRIDE:-} ]]; then
		printf '%s\n' "$BREW_FREE_DISK_MB_OVERRIDE"
		return 0
	fi
	df -Pm / 2>/dev/null | awk 'NR==2 {print $4}'
}

# Basic logging
log_info() {
	local ts
	ts="$(date '+%Y-%m-%d %H:%M:%S')"
	echo "$ts [INFO] [brew_maintenance] $*" | tee -a "$LOG_DIR/brew_maintenance.log"
}

log_warn() {
	local ts
	ts="$(date '+%Y-%m-%d %H:%M:%S')"
	echo "$ts [WARNING] [brew_maintenance] $*" | tee -a "$LOG_DIR/brew_maintenance.log"
}

log_info "Homebrew maintenance started"

# Check if Homebrew is installed
if ! command -v brew >/dev/null 2>&1; then
	log_warn "Homebrew not found, skipping maintenance"
	exit 0
fi

UPDATED_PACKAGES=0
UPDATED_CASKS=0
PRECLEAN_DONE=0
SKIP_UPGRADES_LOW_DISK=0
PRECLEAN_THRESHOLD_MB="${BREW_PRECLEAN_THRESHOLD_MB:-10240}"
MIN_FREE_DISK_MB="${BREW_MIN_FREE_DISK_MB:-2048}"

FREE_MB="$(free_disk_mb || echo 0)"
if [[ $FREE_MB =~ ^[0-9]+$ ]] && ((FREE_MB < PRECLEAN_THRESHOLD_MB)); then
	log_warn "Low free disk space detected (${FREE_MB} MB < ${PRECLEAN_THRESHOLD_MB} MB); running Homebrew cleanup before upgrades..."
	brew autoremove 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log" || log_warn "Pre-upgrade autoremove had issues"
	brew cleanup --prune="${BREW_CLEAN_PRUNE_DAYS:-30}" 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log" || log_warn "Pre-upgrade cleanup had issues"
	PRECLEAN_DONE=1
	FREE_MB="$(free_disk_mb || echo 0)"
fi
if [[ $FREE_MB =~ ^[0-9]+$ ]] && ((FREE_MB < MIN_FREE_DISK_MB)); then
	log_warn "Critically low free disk space (${FREE_MB} MB < ${MIN_FREE_DISK_MB} MB); skipping package and cask upgrades to prevent disk exhaustion."
	SKIP_UPGRADES_LOW_DISK=1
fi

# Update Homebrew
log_info "Updating Homebrew..."
if brew update 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
	log_info "Homebrew updated successfully"
else
	log_warn "Homebrew update had issues, continuing anyway"
fi

# Check system health
log_info "Running brew doctor..."
BREW_DOCTOR_OUTPUT=$(brew doctor 2>&1 || true)
if [[ ${BREW_DOCTOR_OUTPUT} == *"Your system is ready to brew"* ]]; then
	log_info "brew doctor: System ready to brew"
else
	log_warn "brew doctor reported issues:"
	log_warn "${BREW_DOCTOR_OUTPUT}"
fi

if ((SKIP_UPGRADES_LOW_DISK == 0)); then
	# Optimization: Pre-fetch all outdated info if jq is available
	# This consolidates 3 slow calls (outdated, outdated --greedy, outdated --greedy-latest) into 1
	OPTI_FETCH_DONE=0
	OUTDATED_PACKAGES_LIST=""
	OUTDATED_CASKS_LIST=""
	LATEST_CASKS_LIST=""

	if command -v jq >/dev/null 2>&1; then
		log_info "Checking for outdated packages and casks (optimized)..."
		# --greedy includes both auto_updates and latest casks
		ALL_OUTDATED_JSON=$(brew outdated --json=v2 --greedy 2>/dev/null || true)

		if [[ -n $ALL_OUTDATED_JSON ]]; then
			# Parse formulae (packages)
			OUTDATED_PACKAGES_LIST=$(jq -r '.formulae[].name' <<<"$ALL_OUTDATED_JSON" 2>/dev/null || true)

			# Parse all outdated casks (equivalent to --greedy)
			OUTDATED_CASKS_LIST=$(jq -r '.casks[].name' <<<"$ALL_OUTDATED_JSON" 2>/dev/null || true)

			# Parse casks that are outdated because they are :latest version
			# We assume they have current_version == "latest"
			LATEST_CASKS_LIST=$(jq -r '.casks[] | select(.current_version == "latest") | .name' <<<"$ALL_OUTDATED_JSON" 2>/dev/null || true)

			OPTI_FETCH_DONE=1
			log_info "Optimized fetch complete."
		fi
	fi

	# Check what's outdated (packages)
	# Optimization: Capture output once to avoid double execution of slow 'brew outdated'
	if [[ $OPTI_FETCH_DONE -eq 0 ]]; then
		log_info "Checking for outdated packages..."
		OUTDATED_PACKAGES_LIST=$(brew outdated 2>/dev/null || true)
	fi

	if [[ -n $OUTDATED_PACKAGES_LIST ]]; then
		OUTDATED_PACKAGES=$(wc -l <<<"$OUTDATED_PACKAGES_LIST" | tr -d ' ')
	else
		OUTDATED_PACKAGES=0
	fi

	if ((OUTDATED_PACKAGES > 0)); then
		log_info "Found ${OUTDATED_PACKAGES} outdated packages"
		echo "$OUTDATED_PACKAGES_LIST" | tee -a "$LOG_DIR/brew_maintenance.log"

		# Upgrade packages
		log_info "Upgrading packages..."
		if brew upgrade 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
			UPDATED_PACKAGES=$OUTDATED_PACKAGES
			log_info "Successfully upgraded ${UPDATED_PACKAGES} packages"
		else
			log_warn "Package upgrade encountered issues"
		fi
	else
		log_info "All packages are up to date"
	fi

	# Check what's outdated (casks) - including auto-updating apps
	if [[ $OPTI_FETCH_DONE -eq 0 ]]; then
		log_info "Checking for outdated casks (including auto-updating apps)..."
		OUTDATED_CASKS_LIST=$(brew outdated --cask --greedy 2>/dev/null || true)
	fi

	if [[ -n $OUTDATED_CASKS_LIST ]]; then
		OUTDATED_CASKS=$(wc -l <<<"$OUTDATED_CASKS_LIST" | tr -d ' ')
	else
		OUTDATED_CASKS=0
	fi

	if ((OUTDATED_CASKS > 0)); then
		log_info "Found ${OUTDATED_CASKS} outdated casks"
		echo "$OUTDATED_CASKS_LIST" | tee -a "$LOG_DIR/brew_maintenance.log"

		# Upgrade casks with comprehensive flags
		log_info "Upgrading casks (including auto-updating apps)..."

		# First, try upgrading with --greedy-auto-updates (like you used manually)
		if brew upgrade --cask --greedy-auto-updates 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
			log_info "Successfully upgraded casks with auto-updates"
			UPDATED_CASKS=$OUTDATED_CASKS
		else
			log_warn "Cask upgrade with --greedy-auto-updates had issues, trying basic --greedy"

			# Fallback to basic greedy upgrade
			if brew upgrade --cask --greedy 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
				log_info "Successfully upgraded casks with basic --greedy"
				UPDATED_CASKS=$OUTDATED_CASKS
				# FLAG: We used full greedy, so no need to check latest again.
				FULL_GREEDY_USED=1
			else
				log_warn "Cask upgrade encountered issues"
			fi
		fi
	else
		log_info "All casks are up to date"
	fi

	# Check for casks that need --greedy-latest flag
	# Performance Optimization: Skip this check if:
	# 1. No casks were outdated even with --greedy (superset of --greedy-latest)
	# 2. We already performed a full --greedy upgrade (which includes :latest)
	if ((OUTDATED_CASKS == 0)); then
		log_info "Skipping :latest check (no outdated casks found with --greedy)"
		LATEST_CASKS=0
	elif [[ ${FULL_GREEDY_USED:-0} == "1" ]]; then
		log_info "Skipping :latest check (already upgraded via full --greedy)"
		LATEST_CASKS=0
	else
		if [[ $OPTI_FETCH_DONE -eq 0 ]]; then
			log_info "Checking for casks with version :latest..."
			LATEST_CASKS_LIST=$(brew outdated --cask --greedy-latest 2>/dev/null || true)
		fi

		if [[ -n $LATEST_CASKS_LIST ]]; then
			LATEST_CASKS=$(wc -l <<<"$LATEST_CASKS_LIST" | tr -d ' ')
		else
			LATEST_CASKS=0
		fi
	fi

	if ((LATEST_CASKS > 0)); then
		log_info "Found ${LATEST_CASKS} casks with version :latest that can be upgraded"
		echo "$LATEST_CASKS_LIST" | tee -a "$LOG_DIR/brew_maintenance.log"

		# Optionally upgrade these (they may be more frequent updates)
		if [[ ${UPDATE_GREEDY_LATEST:-0} == "1" ]]; then
			log_info "Upgrading casks with version :latest..."
			if brew upgrade --cask --greedy-latest 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
				log_info "Successfully upgraded casks with version :latest"
				UPDATED_CASKS=$((UPDATED_CASKS + LATEST_CASKS))
			else
				log_warn "Greedy-latest cask upgrade had issues"
			fi
		else
			log_info "Skipping :latest casks (set UPDATE_GREEDY_LATEST=1 to enable)"
		fi
	fi
fi

# Repair leftover Caskroom dirs that brew doctor flags as missing valid
# metadata. Homebrew only treats a token as installed when
# .metadata/*/*/Casks/*.{rb,json} exists. Interrupted upgrades leave
# *.upgrading staging dirs, and renamed casks (windsurf@next ->
# devin-desktop@next) leave an old token directory. Do NOT brew uninstall
# those leftovers: renamed tokens alias to the replacement and would
# clobber the live app.
CASKROOM="$(brew --caskroom 2>/dev/null || true)"
if [[ -n ${CASKROOM} && -d $CASKROOM ]]; then
	log_info "Checking Caskroom directories for leftover/invalid metadata..."
	shopt -s nullglob
	for dir in "$CASKROOM"/*; do
		[[ -d $dir ]] || continue
		token="${dir##*/}"
		has_caskfile=0
		if [[ -d $dir/.metadata ]] && [[ -n $(find "$dir/.metadata" \( -path "*/Casks/*.rb" -o -path "*/Casks/*.json" \) -print -quit 2>/dev/null) ]]; then
			has_caskfile=1
		fi
		has_real_version=0
		for child in "$dir"/*; do
			[[ -e $child ]] || continue
			base="${child##*/}"
			[[ $base == *.upgrading ]] && continue
			has_real_version=1
		done
		if ((has_caskfile)); then
			for leftover in "$dir"/*.upgrading; do
				[[ -e $leftover ]] || continue
				log_warn "Removing leftover upgrade staging dir for ${token}: ${leftover}"
				destructive_rm_rf "$leftover" || log_warn "Could not remove upgrade staging directory for $token"
			done
			continue
		fi
		if ((has_real_version)); then
			log_warn "Caskroom/${token} has no valid metadata but still has a staged version; skip auto-remove"
			continue
		fi
		log_warn "Removing Caskroom leftover without valid metadata: ${token}"
		destructive_rm_rf "$dir" || log_warn "Could not remove Caskroom leftover for $token"
	done
	shopt -u nullglob
fi

# Cleanup
if ((PRECLEAN_DONE == 0)); then
	log_info "Cleaning up Homebrew cache and old versions..."
	if brew autoremove 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
		log_info "Successfully removed unused dependencies"
	else
		log_warn "Autoremove had issues"
	fi

	if brew cleanup --prune="${BREW_CLEAN_PRUNE_DAYS:-30}" 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
		log_info "Successfully cleaned up old versions (older than ${BREW_CLEAN_PRUNE_DAYS:-30} days)"
	else
		log_warn "Cleanup had issues"
	fi
fi

# Check for failed brew services and restart them
log_info "Checking Homebrew services..."
if brew services list >/dev/null 2>&1; then
	FAILED_SERVICES=$(brew services list 2>/dev/null | awk 'NR>1 && $2!="started" && $2!="none" {print $1" "$2}' || true)
	if [[ -n ${FAILED_SERVICES} ]]; then
		log_warn "Found failed brew services:"
		echo "${FAILED_SERVICES}" | tee -a "$LOG_DIR/brew_maintenance.log"

		echo "${FAILED_SERVICES}" | while IFS= read -r line; do
			svc_name=$(echo "$line" | awk '{print $1}')
			log_info "Attempting to restart service: $svc_name"
			if brew services restart "$svc_name" 2>&1 | tee -a "$LOG_DIR/brew_maintenance.log"; then
				log_info "Successfully restarted $svc_name"
			else
				log_warn "Failed to restart $svc_name"
			fi
		done
	else
		log_info "All Homebrew services are running normally"
	fi
fi

# Final status
TOTAL_UPDATES=$((UPDATED_PACKAGES + UPDATED_CASKS))
if ((SKIP_UPGRADES_LOW_DISK == 1)); then
	STATUS_MSG="Skipped upgrades due to critically low disk space (${FREE_MB:-?} MB free)"
elif ((TOTAL_UPDATES > 0)); then
	STATUS_MSG="Updated ${UPDATED_PACKAGES} packages, ${UPDATED_CASKS} casks"
else
	STATUS_MSG="All packages and casks up to date"
fi

# Notification
if [[ ${MAINTENANCE_NO_NOTIFY:-0} != "1" ]]; then
	if command -v terminal-notifier >/dev/null 2>&1; then
		terminal-notifier -title "Homebrew Maintenance" \
			-message "${STATUS_MSG}" \
			-group "maintenance" 2>/dev/null || true
	elif command -v osascript >/dev/null 2>&1; then
		osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' -- "${STATUS_MSG}" "Homebrew Maintenance" 2>/dev/null || true
	fi
fi

log_info "Homebrew maintenance complete: ${STATUS_MSG}"
echo "Homebrew maintenance completed successfully!"
