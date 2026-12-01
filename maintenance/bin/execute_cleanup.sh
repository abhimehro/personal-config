#!/usr/bin/env bash
# Manual one-shot cleanup of browser/system caches and temps.
#
# SAFETY: Default is --dry-run. Live deletes require --yes.
# Recovery: caches regenerate; Downloads are not touched here. Prefer Time Machine
# for anything unexpected. See docs/destructive-automation-safety.md.
set -euo pipefail

DRY_RUN=1
YES=0
SAW_DRY_RUN=0
SAW_YES=0
for arg in "$@"; do
	case "$arg" in
	--dry-run | -n)
		SAW_DRY_RUN=1
		DRY_RUN=1
		;;
	--yes | --run)
		SAW_YES=1
		YES=1
		if [[ $SAW_DRY_RUN -eq 0 ]]; then
			DRY_RUN=0
		fi
		;;
	-h | --help)
		cat <<'EOF'
Usage: execute_cleanup.sh [--dry-run|--yes]

  --dry-run   (default) Preview removals; do not delete.
  --yes       Perform removals.

Recovery: browser/system caches regenerate on next use.
EOF
		exit 0
		;;
	*)
		echo "error: unknown argument: $arg" >&2
		exit 2
		;;
	esac
done

# SECURITY: --dry-run wins over --yes when both are present.
if [[ $SAW_DRY_RUN -eq 1 && $SAW_YES -eq 1 ]]; then
	echo "error: conflicting flags --dry-run and --yes; using preview only" >&2
	DRY_RUN=1
	YES=0
fi

if [[ $DRY_RUN -eq 0 && $YES -ne 1 ]]; then
	echo "error: live cleanup requires --yes" >&2
	exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# SECURITY: common.sh sources config.env which sets DRY_RUN=0; keep our CLI gate.
__execute_cleanup_dry_run="$DRY_RUN"
COMMON_CANDIDATES=(
	"${SCRIPT_DIR}/../lib/common.sh"
	"${HOME}/Library/Maintenance/lib/common.sh"
	"${HOME}/Scripts/maintenance/common.sh"
)
COMMON_LOADED=0
for candidate in "${COMMON_CANDIDATES[@]}"; do
	if [[ -f $candidate ]]; then
		# shellcheck disable=SC1090
		source "$candidate"
		COMMON_LOADED=1
		break
	fi
done
DRY_RUN="$__execute_cleanup_dry_run"

if [[ $COMMON_LOADED -eq 1 ]] && declare -F log_file_init >/dev/null 2>&1; then
	log_file_init "execute_cleanup"
fi

percent_used() {
	local path="${1:-/}"
	df -P "$path" | awk 'NR==2 {print $5}' | tr -d '%'
}

echo "🧹 EXECUTING SAFE CLEANUP"
echo "========================="
if [[ $DRY_RUN -eq 1 ]]; then
	echo "[DRY RUN] Preview only — re-run with --yes to delete."
fi
echo ""

DISK_BEFORE=$(percent_used "/")
echo "💽 Disk usage before cleanup: ${DISK_BEFORE}%"
echo ""

total_freed=0

# Function to safely remove and report
safe_remove() {
	local path="$1"
	local desc="$2"
	local size_before=0

	if [[ -d $path ]] || [[ -f $path ]]; then
		# SECURITY: failed/partial `du` must not leave multi-line size_before.
		size_before=$(du -sk "$path" 2>/dev/null | awk 'NF {print $1; exit}') || size_before=0
		[[ $size_before =~ ^[0-9]+$ ]] || size_before=0
		if [[ $DRY_RUN -eq 1 ]]; then
			echo "[DRY RUN] Would remove $desc (${size_before}KB)"
			total_freed=$((total_freed + size_before))
			return 0
		fi
		echo -n "🗑️  $desc..."
		if rm -rf "$path" 2>/dev/null; then
			echo " ✅ (${size_before}KB freed)"
			total_freed=$((total_freed + size_before))
		else
			echo " ❌ (failed)"
		fi
	else
		echo "ℹ️  $desc: not found"
	fi
}

echo "1. Clearing browser caches (you'll need to log back in):"
safe_remove "${HOME}/Library/Caches/com.google.Chrome/Default/Cache" "Chrome cache"
safe_remove "${HOME}/Library/Caches/com.brave.Browser/Default/Cache" "Brave cache"
safe_remove "${HOME}/Library/Caches/com.microsoft.edgemac/Default/Cache" "Edge cache"
safe_remove "${HOME}/Library/Caches/com.apple.Safari/Cache.db" "Safari cache"

echo ""
echo "2. Clearing system caches:"
safe_remove "${HOME}/Library/Caches/com.apple.QuickTime/Downloads" "QuickTime downloads"
safe_remove "${HOME}/Library/Caches/CloudKit" "CloudKit cache"

echo ""
echo "3. Development cache cleanup (safe operations only):"

# Only do safe, quick operations
if command -v brew >/dev/null 2>&1; then
	if [[ $DRY_RUN -eq 1 ]]; then
		echo "[DRY RUN] Would run brew cleanup --prune=1"
	else
		echo -n "🍺 Homebrew cleanup..."
		if timeout 30 brew cleanup --prune=1 >/dev/null 2>&1; then
			echo " ✅"
		else
			echo " ⏰ (timed out)"
		fi
	fi
fi

echo ""
echo "4. Clearing temporary files:"
temp_freed=0
# SECURITY: NUL-delimit discovery/sizing/delete so spaces/apostrophes do not
# break preview under set -euo pipefail (bash 3.2-safe; no mapfile).
for temp_dir in "${TMPDIR:-/tmp}" "/tmp"; do
	if [[ -d $temp_dir ]]; then
		temp_size=0
		file_count=0
		while IFS= read -r -d '' path; do
			size=$(du -sk "$path" 2>/dev/null | awk 'NF {print $1; exit}') || size=0
			[[ $size =~ ^[0-9]+$ ]] || size=0
			temp_size=$((temp_size + size))
			file_count=$((file_count + 1))
		done < <(find "$temp_dir" -type f -user "$(whoami)" -mtime +0 -print0 2>/dev/null || true)

		if [[ $file_count -gt 0 ]]; then
			if [[ $DRY_RUN -eq 1 ]]; then
				echo "[DRY RUN] Would remove ${file_count} temporary file(s) (~${temp_size}KB) in $temp_dir"
			else
				find "$temp_dir" -type f -user "$(whoami)" -mtime +0 -print0 2>/dev/null |
					xargs -0 rm -f 2>/dev/null || true
				echo "🗑️  Temporary files: ✅ (${temp_size}KB freed)"
			fi
			temp_freed=$((temp_freed + temp_size))
		fi
	fi
done

if ((temp_freed == 0)); then
	echo "ℹ️  No temporary files to clean"
fi

echo ""
echo "5. Clearing old logs:"
log_freed=0
if [[ -d "${HOME}/Library/Logs" ]]; then
	log_size=0
	file_count=0
	while IFS= read -r -d '' path; do
		size=$(du -sk "$path" 2>/dev/null | awk 'NF {print $1; exit}') || size=0
		[[ $size =~ ^[0-9]+$ ]] || size=0
		log_size=$((log_size + size))
		file_count=$((file_count + 1))
	done < <(find "${HOME}/Library/Logs" -name "*.log" -mtime +7 -print0 2>/dev/null || true)

	if [[ $file_count -gt 0 ]]; then
		if [[ $DRY_RUN -eq 1 ]]; then
			echo "[DRY RUN] Would remove ${file_count} old log file(s) (~${log_size}KB)"
		else
			find "${HOME}/Library/Logs" -name "*.log" -mtime +7 -print0 2>/dev/null |
				xargs -0 rm -f 2>/dev/null || true
			echo "🗑️  Old log files: ✅ (${log_size}KB freed)"
		fi
		log_freed=$log_size
	fi
fi

if ((log_freed == 0)); then
	echo "ℹ️  No old log files to clean"
fi

echo ""
echo "6. System font cache refresh:"
if [[ $DRY_RUN -eq 1 ]]; then
	echo "[DRY RUN] Would refresh font caches (atsutil databases -remove)"
else
	echo -n "🔤 Refreshing font caches..."
	if atsutil databases -remove >/dev/null 2>&1; then
		echo " ✅ (restart recommended for full effect)"
	else
		echo " ❌ (requires admin privileges)"
	fi
fi

echo ""
echo "7. DNS cache refresh:"
if [[ $DRY_RUN -eq 1 ]]; then
	echo "[DRY RUN] Would flush DNS cache (dscacheutil / mDNSResponder)"
else
	echo -n "🌐 Clearing DNS cache..."
	if sudo dscacheutil -flushcache >/dev/null 2>&1 && sudo killall -HUP mDNSResponder >/dev/null 2>&1; then
		echo " ✅"
	else
		echo " ⏰ (requires admin privileges - run manually if needed)"
	fi
fi

DISK_AFTER=$(percent_used "/")
echo ""
echo "📊 CLEANUP RESULTS"
echo "=================="
echo "💽 Disk usage before: ${DISK_BEFORE}%"
echo "💽 Disk usage after:  ${DISK_AFTER}%"

saved=0
if ((DISK_BEFORE > DISK_AFTER)); then
	saved=$((DISK_BEFORE - DISK_AFTER))
	echo "✅ Total space freed: ${saved}% of disk"
else
	echo "ℹ️  System was already quite clean"
fi

total_mb=$((total_freed / 1024))
if ((total_mb > 0)); then
	echo "📁 Files removed (or previewed): ~${total_mb}MB"
fi

if [[ $DRY_RUN -eq 1 ]]; then
	echo ""
	echo "Re-run with --yes to apply deletions."
	exit 0
fi

if declare -F log_info >/dev/null 2>&1; then
	log_info "Safe cleanup execution complete"
fi
if declare -F notify >/dev/null 2>&1; then
	notify "Cleanup Complete" "Freed ${saved:-0}% disk space. Check large directories manually."
fi

echo "✅ Safe cleanup complete!"
