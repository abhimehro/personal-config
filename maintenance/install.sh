#!/usr/bin/env bash

# Maintenance Scripts Installation
# Installs scripts to ~/Library/Maintenance and sets up launchd agents

set -euo pipefail

SCRIPT_DIR="$(CDPATH='' cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
INSTALL_DIR="${INSTALL_DIR:-$HOME/Library/Maintenance}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
LAUNCHAGENTS_DIR="${LAUNCHAGENTS_DIR:-$HOME/Library/LaunchAgents}"

echo "🔧 Installing maintenance scripts..."

# Render every template before unloading or replacing any existing job.
render_dir="$(mktemp -d 2>/dev/null || mktemp -d -t 'maintenance-launchagents')"
cleanup_render_dir() {
	local rendered
	for rendered in "$render_dir"/*.plist; do
		rm -f "$rendered"
	done
	rmdir "$render_dir"
}
trap cleanup_render_dir EXIT
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd -P)"
for template in "$SCRIPT_DIR"/launchd/com.abhimehrotra.maint.*.plist; do
	if [[ ! -f $template || -L $template ]]; then
		echo "Invalid maintenance template: ${template##*/}" >&2
		exit 1
	fi
	python3 "$REPO_ROOT/scripts/render_launchagent.py" "$template" \
		--maintenance-dir "$INSTALL_DIR" --maintenance-logs "$LOG_DIR" >"$render_dir/${template##*/}"
done

# A partial checkout must not silently retire a working scheduled job.
required_jobs=(
	brew gitnexus-autosync googledrivebackup.full googledrivebackup.light
	healthcheck monthly screencapture-nag-remover servicemonitor systemcleanup
	trunk-upgrade weekly
)
for job in "${required_jobs[@]}"; do
	plist="com.abhimehrotra.maint.$job.plist"
	if [[ ! -s "$render_dir/$plist" ]]; then
		echo "Missing required maintenance template: $plist" >&2
		exit 1
	fi
done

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

# Install the staged copies without writing user paths back to the checkout.
echo "📝 Installing rendered launchd plists..."
install -m 644 "$render_dir/"*.plist "$LAUNCHAGENTS_DIR/"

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
