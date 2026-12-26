#!/bin/bash

# ==============================================================================
# service_optimizer.sh
#
# Purpose:
#   Disables non-essential macOS background services and kills unwanted widget
#   extensions to reduce system resource usage, memory consumption, and excessive
#   crash reports. This script automates the manual steps outlined in the
#   `macos-disabled-services.md` document.
#
# Requirements:
#   - Must be run with sudo privileges to manage system-level launchd services.
#
# Idempotent:
#   This script is safe to run multiple times. It checks if services are
#   already disabled before attempting to disable them again.
# ==============================================================================

# launchd runs without a login shell; create the log dir so output is not lost.
LOG_DIR="$HOME/Library/Logs/maintenance"
mkdir -p "$LOG_DIR" 2>/dev/null || true

set -euo pipefail
# The installer sets HOME in the LaunchAgent environment.
: "${HOME:?HOME must name a home directory for the current user}"

# -----------------------------------------------------------------------------
# Leave-alone exclusions
# These exclusions prevent launchd-driven relaunch loops, system instability,
# VM disruption, Spotlight interference, and audio dropouts. ReportCrash*
# containment is owned by scripts/report-daemons-watchdog.sh only.
# -----------------------------------------------------------------------------
_SO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$_SO_DIR/../lib/process_exclusions.sh"

# --- Pre-flight Checks ---

RUN_AS_ROOT=false
if [[ $EUID -eq 0 ]]; then
	RUN_AS_ROOT=true
else
	echo "[INFO] Running without root privileges; system-level services will be skipped."
fi

# Determine the target user's ID for GUI services.
# Prefer the console owner on macOS, otherwise fall back to the current user.
if [[ $(uname -s) == "Darwin" ]] && CURRENT_UID=$(stat -f%u /dev/console 2>/dev/null) && [[ -n $CURRENT_UID ]]; then
	: # macOS console owner found
elif [[ -n ${SUDO_USER-} ]]; then
	CURRENT_UID=$(id -u "$SUDO_USER")
else
	CURRENT_UID=$(id -u)
fi

if [[ -z $CURRENT_UID ]]; then
	echo "Error: Could not determine the logged-in user's ID."
	exit 1
fi

echo "--- Service Optimizer ---"
echo "Targeting services for User ID: $CURRENT_UID"
echo

# --- System-Level Services ---

# These services run at the system level and require root privileges.
SYSTEM_SERVICES_TO_DISABLE=(
	"system/com.apple.chronod"     # Widget timeline manager
	"system/com.apple.duetexpertd" # Predictive app launcher (Siri Suggestions)
	"system/com.apple.suggestd"    # Suggestions daemon
	# LEAVE ALONE: ReportCrash.Root must NOT be disabled/killed here.
	# Under RAM pressure, launchctl disable + App Tamer pause created a relaunch
	# storm. Containment is exclusively scripts/report-daemons-watchdog.sh.
)

if [[ $RUN_AS_ROOT == "true" ]]; then
	echo "[1/3] Disabling system-level services..."
	for service in "${SYSTEM_SERVICES_TO_DISABLE[@]}"; do
		# Skip empty entries and protected leave-alone labels (ReportCrash*, audio, VM, etc.).
		[[ -z ${service// /} ]] && continue
		if service_label_is_protected "$service"; then
			echo "  - Skipping protected leave-alone service: $service"
			continue
		fi
		# Check if the service is already disabled to ensure idempotency.
		if launchctl print-disabled "$service" | grep -q '"disabled" => true'; then
			echo "  - Already disabled: $service"
		else
			echo "  - Disabling: $service"
			launchctl disable "$service"
		fi
	done
	echo
else
	echo "[1/3] Skipping system-level services (root required)."
	echo
fi

# --- User-Level Services ---

# These services run at the user level (per-GUI session) and are often
# related to apps and features that are not actively in use.
USER_SERVICES_TO_DISABLE=(
	# LEAVE ALONE: gui ReportCrash* must NOT be disabled/killed here.
	# See maintenance/lib/process_exclusions.sh and report-daemons-watchdog.sh.
	"gui/$CURRENT_UID/com.apple.calendar.CalendarAgentBookmarkMigrationService" # Calendar widget services
	"gui/$CURRENT_UID/com.apple.podcasts.PodcastContentService"                 # Podcasts background content fetching
	"gui/$CURRENT_UID/com.apple.proactived"                                     # Proactive suggestions and predictions
	"gui/$CURRENT_UID/com.apple.peopled"                                        # People/Contacts widget backend
	"gui/$CURRENT_UID/com.apple.knowledge-agent"                                # Knowledge graph agent (powers Siri)
	"gui/$CURRENT_UID/com.apple.appstoreagent"                                  # App Store background agent
	"gui/$CURRENT_UID/com.apple.commerce"                                       # App Store commerce backend
	"gui/$CURRENT_UID/com.apple.photoanalysisd"                                 # Photos background analysis
	"gui/$CURRENT_UID/com.apple.photolibraryd"                                  # Photos library service
)

echo "[2/3] Disabling user-level services for UID $CURRENT_UID..."
for service in "${USER_SERVICES_TO_DISABLE[@]}"; do
	[[ -z ${service// /} ]] && continue
	if service_label_is_protected "$service"; then
		echo "  - Skipping protected leave-alone service: $service"
		continue
	fi
	if launchctl print-disabled "$service" | grep -q '"disabled" => true'; then
		echo "  - Already disabled: $service"
	else
		echo "  - Disabling: $service"
		launchctl disable "$service"
	fi
done
echo

# --- Terminate Unwanted Widget Extensions ---

# This list is based on `macos-disabled-services.md` and includes common
# Apple, Microsoft, and third-party widgets that consume memory.
WIDGETS_TO_KILL=(
	# Apple Widgets
	"CalendarWidgetExtension"
	"StocksWidget"
	"WeatherWidget"
	"NewsToday"
	"TipsWidget"
	"Home"
	"FindMy"
	"Journal"
	"Reminders"
	"Shortcuts"
	"Notes"
	"Photos"
	"World Clock"
	"People"
	"Safari"
	"Screen Time"
	"Batteries"
	"PodcastsWidget"
	# Microsoft Office Widgets
	"Word"
	"Excel"
	"PowerPoint"
	# Third-party Widgets
	"Drafts"
	"Dropover"
	"Yoink"
)

echo "[3/3] Terminating unwanted widget extensions..."
killed_count=0
for widget in "${WIDGETS_TO_KILL[@]}"; do
	# Use pkill to find and kill processes matching the widget name.
	# The -f flag matches against the full command line for better accuracy.
	# Errors are redirected to /dev/null if the process isn't running.
	if pkill -9 -f -- "$widget" &>/dev/null; then
		echo "  - Terminated processes matching: $widget"
		killed_count=$((killed_count + 1))
	fi
done

if [[ $killed_count -eq 0 ]]; then
	echo "  - No running widget extensions from the kill list were found."
fi
echo

echo "--- Optimization Complete ---"
