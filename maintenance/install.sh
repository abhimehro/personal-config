#!/usr/bin/env bash

# Maintenance Scripts Installation
# Installs scripts to ~/Library/Maintenance and sets up launchd agents

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${INSTALL_DIR:-$HOME/Library/Maintenance}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
LAUNCHAGENTS_DIR="${LAUNCHAGENTS_DIR:-$HOME/Library/LaunchAgents}"
LAUNCHD_PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

echo "🔧 Installing maintenance scripts..."

# Create directories
mkdir -p "$INSTALL_DIR/bin"
mkdir -p "$INSTALL_DIR/lib"
mkdir -p "$INSTALL_DIR/conf"
mkdir -p "$LOG_DIR"
mkdir -p "$LAUNCHAGENTS_DIR"

# Unload and clean up old agents BEFORE overwriting their plist files (prevents Error 5: Input/output error cache corruption)
echo "🔄 Unloading old agents..."
for plist in "$LAUNCHAGENTS_DIR"/com.abhimehrotra.maint.*.plist "$LAUNCHAGENTS_DIR"/com.abhimehrotra.maintenance.*.plist; do
	[ -f "$plist" ] || continue
	launchctl bootout "gui/$(id -u)" "$plist" 2>/dev/null || launchctl unload "$plist" 2>/dev/null || true
	rm -f "$plist" 2>/dev/null || true
done

# Copy scripts
echo "📦 Copying scripts to $INSTALL_DIR..."
for script in "$SCRIPT_DIR/bin/"*; do
	if [[ -f $script ]]; then
		install -m 755 "$script" "$INSTALL_DIR/bin/"
	elif [[ -d $script ]]; then
		# Recursively copy directories if they exist in bin/
		# To securely copy a directory and set permissions, we should process
		# each file individually using `install` to perform an atomic copy-and-chmod.
		# NOTE: bash-native expansion; extracted here to avoid repeated fork in inner loop
		script_base="${script##*/}"
		find "$script" -type f -print0 | while IFS= read -r -d '' file; do
			# Calculate the relative path to preserve directory structure.
			relative_path="${file#"$script/"}"
			dest_file="$INSTALL_DIR/bin/${script_base}/$relative_path"

			# Create the destination directory if it doesn't exist.
			# NOTE: bash-native expansion; avoids fork per iteration
			mkdir -p "${dest_file%/*}"

			# Use install to copy with correct permissions.
			if [[ $file == *.sh ]]; then
				install -m 755 "$file" "$dest_file"
			else
				# For non-script files, copy with default file permissions.
				install -m 644 "$file" "$dest_file"
			fi
		done
	fi
done

# Copy shared libraries if exists
if [ -d "$SCRIPT_DIR/lib" ]; then
	echo "📦 Copying shared libraries to $INSTALL_DIR/lib..."
	find "$SCRIPT_DIR/lib" -type f -print0 | while IFS= read -r -d '' file; do
		# Preserve directory structure under lib/
		relative_path="${file#"$SCRIPT_DIR/lib/"}"
		dest_file="$INSTALL_DIR/lib/$relative_path"
		mkdir -p "${dest_file%/*}"
		install -m 644 "$file" "$dest_file"
	done
fi

# Copy configuration if exists
if [ -d "$SCRIPT_DIR/conf" ]; then
	cp -R "$SCRIPT_DIR/conf/"* "$INSTALL_DIR/conf/" 2>/dev/null || true
fi

# Generate plist files with correct paths
echo "📝 Generating launchd plist files..."

# TimeOut is obsolete. ExitTimeOut bounds shutdown grace, not job runtime.
# Keep process-group cleanup enabled (AbandonProcessGroup=false).
readonly launchd_hardening='    <key>StandardInputPath</key>
    <string>/dev/null</string>
    <key>ExitTimeOut</key>
    <integer>30</integer>
    <key>ThrottleInterval</key>
    <integer>30</integer>
    <key>AbandonProcessGroup</key>
    <false/>'
readonly launchd_background='    <key>ProcessType</key>
    <string>Background</string>'

# Brew Maintenance (Daily at 10 AM)
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.brew.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.brew</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>HOMEBREW_NO_ENV_HINTS</key>
        <string>1</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/brew_maintenance.sh</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/brew_maintenance.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/brew_maintenance.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>10</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>KeepAlive</key>
    <false/>

$launchd_hardening
$launchd_background
</dict>
</plist>
EOF

# Health Check (Daily at 8:30 AM)
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.healthcheck.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.healthcheck</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/health_check.sh</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/health_check.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/health_check.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>8</integer>
        <key>Minute</key>
        <integer>30</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>KeepAlive</key>
    <false/>

$launchd_hardening
$launchd_background
</dict>
</plist>
EOF

# System Cleanup (Daily at 9 AM)
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.systemcleanup.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.systemcleanup</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/system_cleanup.sh</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/system_cleanup.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/system_cleanup.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>9</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>KeepAlive</key>
    <false/>

$launchd_hardening
$launchd_background
</dict>
</plist>
EOF

# Weekly Maintenance (Mondays at 9 AM)
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.weekly.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.weekly</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/run_all_maintenance.sh</string>
        <string>weekly</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/maintenance_weekly.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/maintenance_weekly.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Weekday</key>
        <integer>1</integer>
        <key>Hour</key>
        <integer>9</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>KeepAlive</key>
    <false/>

$launchd_hardening
$launchd_background
</dict>
</plist>
EOF

# Monthly Maintenance (1st of month at 6 AM)
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.monthly.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.monthly</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/run_all_maintenance.sh</string>
        <string>monthly</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/maintenance_monthly.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/maintenance_monthly.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Day</key>
        <integer>1</integer>
        <key>Hour</key>
        <integer>6</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>KeepAlive</key>
    <false/>

$launchd_hardening
$launchd_background
</dict>
</plist>
EOF

# Service Monitor (Daily at 8:35 AM)
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.servicemonitor.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.servicemonitor</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/service_monitor.sh</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/servicemonitor-stdout.log</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/servicemonitor-stderr.log</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>8</integer>
        <key>Minute</key>
        <integer>35</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>ProcessType</key>
    <string>Background</string>

$launchd_hardening
</dict>
</plist>
EOF

# Screen Capture Nag Remover (Daily at 10:00 AM)
# Note: Requires Full Disk Access for /bin/bash to modify TCC database
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.screencapture-nag-remover.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.screencapture-nag-remover</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/screencapture_nag_remover.sh</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/screencapture_nag_remover.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/screencapture_nag_remover.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>10</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>

    <key>RunAtLoad</key>
    <true/>

$launchd_hardening
</dict>
</plist>
EOF

# Google Drive Home Backup (Daily at 3:15 AM - Light Mode)
# Skips weekends automatically via script logic to avoid gaming interference
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.googledrivebackup.light.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.googledrivebackup.light</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/google_drive_backup.sh</string>
        <string>--run</string>
        <string>--light</string>
        <string>--no-delete</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/googledrive_backup_light.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/googledrive_backup_light.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>3</integer>
        <key>Minute</key>
        <integer>15</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>KeepAlive</key>
    <false/>

$launchd_hardening
$launchd_background
</dict>
</plist>
EOF

# Google Drive Full Backup (Weekly - Monday at 4:00 AM)
# Runs full backup once a week
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.googledrivebackup.full.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.googledrivebackup.full</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
        <key>AUTOMATED_RUN</key>
        <string>1</string>
        <key>FORCE_RUN</key>
        <string>1</string>
    </dict>

    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/google_drive_backup.sh</string>
        <string>--run</string>
        <string>--full</string>
        <string>--no-delete</string>
    </array>

    <key>StandardOutPath</key>
    <string>$LOG_DIR/googledrive_backup_full.out</string>

    <key>StandardErrorPath</key>
    <string>$LOG_DIR/googledrive_backup_full.err</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Weekday</key>
        <integer>1</integer>
        <key>Hour</key>
        <integer>4</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>

    <key>RunAtLoad</key>
    <false/>

    <key>KeepAlive</key>
    <false/>

$launchd_hardening
$launchd_background
</dict>
</plist>
EOF

# GitNexus Auto Sync (Daily at 12:30 PM; retries at 2:00 PM and 4:00 PM.
# Guard enforces 12:30-12:34, 14:00-14:04, and 16:00-16:04 local start windows
# and skips when the per-day ledger shows a completed cycle today.)
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.gitnexus-autosync.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.gitnexus-autosync</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
    </dict>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/gitnexus_auto_sync_once.sh</string>
    </array>
    <key>StandardOutPath</key>
    <string>$LOG_DIR/gitnexus-auto-sync-launchd.out</string>
    <key>StandardErrorPath</key>
    <string>$LOG_DIR/gitnexus-auto-sync-launchd.err</string>
    <key>StartCalendarInterval</key>
    <array>
        <dict>
            <key>Hour</key>
            <integer>12</integer>
            <key>Minute</key>
            <integer>30</integer>
        </dict>
        <dict>
            <key>Hour</key>
            <integer>14</integer>
            <key>Minute</key>
            <integer>0</integer>
        </dict>
        <dict>
            <key>Hour</key>
            <integer>16</integer>
            <key>Minute</key>
            <integer>0</integer>
        </dict>
    </array>
    <key>RunAtLoad</key>
    <false/>
    <key>ProcessType</key>
    <string>Background</string>
    <key>Nice</key>
    <integer>10</integer>

$launchd_hardening
</dict>
</plist>
EOF

# Trunk Upgrade Preview (Weekly, Mondays at 11:00 AM)
# Runs trunk_upgrade_guarded.sh, which runs preview-only `trunk upgrade --dry-run`
# checks under repo_maintenance_guard.py's writer.lock without modifying repos.
# Scheduled after the 9:00 AM weekly maintenance so it does not contend with it.
cat >"$LAUNCHAGENTS_DIR/com.abhimehrotra.maint.trunk-upgrade.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.abhimehrotra.maint.trunk-upgrade</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$LAUNCHD_PATH</string>
        <key>MAINTENANCE_HOME</key>
        <string>$INSTALL_DIR</string>
    </dict>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$INSTALL_DIR/bin/trunk_upgrade_guarded.sh</string>
    </array>
    <key>StandardOutPath</key>
    <string>$LOG_DIR/trunk-upgrade-launchd.out</string>
    <key>StandardErrorPath</key>
    <string>$LOG_DIR/trunk-upgrade-launchd.err</string>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Weekday</key>
        <integer>1</integer>
        <key>Hour</key>
        <integer>11</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>
    <key>RunAtLoad</key>
    <false/>
    <key>ProcessType</key>
    <string>Background</string>
    <key>Nice</key>
    <integer>10</integer>

$launchd_hardening
</dict>
</plist>
EOF

# Keep checked-in launchd sources aligned with the generated agents when targeting real HOME.
# install.sh is authoritative; maintenance/launchd/ is a snapshot.
if [[ ${SKIP_REPO_LAUNCHD_SYNC:-0} != "1" && $INSTALL_DIR == "$HOME/Library/Maintenance" && $LOG_DIR == "$HOME/Library/Logs/maintenance" && $LAUNCHAGENTS_DIR == "$HOME/Library/LaunchAgents" ]]; then
	REPO_LAUNCHD="$SCRIPT_DIR/launchd"
	mkdir -p "$REPO_LAUNCHD/archive"
	echo "📂 Syncing generated plists into $REPO_LAUNCHD..."
	shopt -s nullglob
	for old in "$REPO_LAUNCHD"/com.abhimehrotra.maintenance.*.plist; do
		echo "  archiving stale $(basename "$old")"
		mv "$old" "$REPO_LAUNCHD/archive/"
	done
	for plist in "$LAUNCHAGENTS_DIR"/com.abhimehrotra.maint.*.plist; do
		[ -f "$plist" ] || continue
		install -m 644 "$plist" "$REPO_LAUNCHD/"
		echo "  synced $(basename "$plist")"
	done
	shopt -u nullglob
fi

# Enable and bootstrap new agents (launchctl load silently no-ops if a label
# is marked disabled in launchd's persistent override database).
echo "✅ Enabling and loading new agents..."
GUI_DOMAIN="gui/$(id -u)"
for plist in "$LAUNCHAGENTS_DIR"/com.abhimehrotra.maint.*.plist; do
	[ -f "$plist" ] || continue
	# NOTE: bash-native expansion; avoids fork per iteration
	plist_base="${plist##*/}"
	label="${plist_base%.plist}"
	launchctl enable "${GUI_DOMAIN}/${label}" 2>/dev/null || true
	if ! launchctl bootstrap "${GUI_DOMAIN}" "$plist" 2>/dev/null; then
		launchctl load -w "$plist" 2>&1 || true
	fi
	if ! launchctl print "${GUI_DOMAIN}/${label}" >/dev/null 2>&1; then
		echo "⚠️  Warning: Failed to verify loaded agent ${label}" >&2
	fi
done

echo ""
echo "✨ Installation complete!"
echo ""
echo "Installed scripts to: $INSTALL_DIR/bin/"
echo "Installed shared libraries to: $INSTALL_DIR/lib/"
echo "Logs will be written to: $LOG_DIR/"
echo ""
echo "Scheduled maintenance tasks:"
echo "  • Health Check: Daily at 8:30 AM"
echo "  • Service Monitor: Daily at 8:35 AM"
echo "  • System Cleanup: Daily at 9:00 AM"
echo "  • Brew Maintenance: Daily at 10:00 AM"
echo "  • Screen Capture Nag Remover: Daily at 10:00 AM"
echo "  • Google Drive Backup (Light): Daily at 3:15 AM (Tue-Sun)"
echo "  • Google Drive Backup (Full): Monday at 4:00 AM"
echo "  • Weekly Maintenance: Mondays at 9:00 AM"
echo "  • Monthly Maintenance: 1st of month at 6:00 AM"
echo "  • GitNexus Auto Sync: Daily at 12:30 PM (retries 2:00 PM, 4:00 PM; 5-min start windows)"
echo "  • Trunk Upgrade Preview: Mondays at 11:00 AM (preview-only --dry-run)"
echo ""
echo "To test a script manually:"
echo "  bash $INSTALL_DIR/bin/brew_maintenance.sh"
echo ""
echo "To view logs:"
echo "  tail -f $LOG_DIR/brew_maintenance.log"
echo ""
echo "To check agent status:"
echo "  launchctl list | grep maint"
