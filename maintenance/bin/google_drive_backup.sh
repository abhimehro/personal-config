#!/usr/bin/env bash
set -euo pipefail
# Ensure HOME is set in launchd environment (which lacks login shell context)
export HOME=${HOME:-/Users/speedybee}

# launchd runs without a login shell; create the log dir so output is not lost.
LOG_DIR="$HOME/Library/Logs/maintenance"
mkdir -p "$LOG_DIR" 2>/dev/null || true

# Google Drive Backup Script
# Supports --light (daily) and --full (weekly) modes.
# Light: Backs up critical configs and documents.
# Full: Backs up everything including media and large files.
# Explicit environment overrides config; --dest takes precedence over both.
env_root="${GDRIVE_ROOT:-}"
env_dest="${GOOGLE_DRIVE_BACKUP_DEST:-}"
CONFIG_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../conf" && pwd)/config.env"
if [[ -e $CONFIG_FILE || -L $CONFIG_FILE ]]; then
	# shellcheck disable=SC1090
	source "$CONFIG_FILE" || {
		echo "ERROR: Cannot load backup configuration." >&2; exit 1
	}
fi
CLOUD_ROOT="$HOME/Library/CloudStorage"
drive_root="${env_root:-${GDRIVE_ROOT:-$CLOUD_ROOT}}"
DEST="${env_dest:-${GOOGLE_DRIVE_BACKUP_DEST:-}}"
explicit_dest=0

# Determine Excludes File
if [[ -n ${MAINTENANCE_HOME-} ]]; then
	EXCLUDES_FILE_DEFAULT="$MAINTENANCE_HOME/conf/backup.exclude"
else
	EXCLUDES_FILE_DEFAULT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../conf" && pwd)/backup.exclude"
fi

usage() {
	cat <<'EOF'
Usage:
  google_drive_backup.sh [--run] [--dry-run] [--light|--full] [--no-delete] [--dest PATH] [--excludes FILE]

Modes:
  --light       (Default) Backup only critical configs and documents.
                Skips Movies, Downloads, Pictures, etc.
  --full        Backup everything defined in CORE.

Options:
  --run         Perform actual backup.
  --dry-run     (Default) Show what would happen.
  --no-delete   Don't delete files from destination (safer).
  --dest        Existing absolute directory; local targets require this flag.

Schedule:
  Light backups skip Monday unless FORCE_RUN=1 is set.
EOF
}

DRY_RUN=1
DELETE=1
MODE="light"
EXCLUDES_FILE="$EXCLUDES_FILE_DEFAULT"

while [[ $# -gt 0 ]]; do
	case "$1" in
	--run)
		DRY_RUN=0
		shift
		;;
	--dry-run)
		DRY_RUN=1
		shift
		;;
	--light)
		MODE="light"
		shift
		;;
	--full)
		MODE="full"
		shift
		;;
	--no-delete)
		DELETE=0
		shift
		;;
	--dest)
		[[ -n ${2:-} ]] || {
			echo "ERROR: --dest requires a path" >&2; exit 2
		}
		explicit_dest=1
		DEST="$2"
		shift 2
		;;
	--excludes)
		EXCLUDES_FILE="$2"
		shift 2
		;;
	-h | --help)
		usage
		exit 0
		;;
	*)
		echo "Unknown arg: $1" >&2
		usage
		exit 2
		;;
	esac
done

# Check Schedule Conflicts for Light Mode
DAY_OF_WEEK=$(date +%u) # 1=Mon, 6=Sat, 7=Sun

if [[ $MODE == "light" ]]; then
	# Skip on Mondays (Day 1) because Full Backup runs then
	if [[ $DAY_OF_WEEK -eq 1 ]] && [[ ${FORCE_RUN:-0} != "1" ]]; then
		echo "Skipping Light Backup on Monday (Full Backup scheduled for 4:00 AM)."
		exit 0
	fi

	# Note: Weekend pause removed per user request (Tue-Sun schedule active)
fi

# Never create a missing destination. Reject symlinks, traversal and
# noncanonical paths even when an explicit local destination was requested.
physical_dir() {
	[[ $1 == /* && -d $1 && ! -L $1 && $1 != *$'\n'* ]] &&
		[[ $(CDPATH='' cd -P -- "$1" && pwd -P) == "$1" ]]
}

drive_item() {
	/usr/bin/xattr "$1" 2>/dev/null | /usr/bin/grep -Fx 'com.google.drivefs.item-id#S' >/dev/null
}

verify_destination() {
	local -a accounts
	local my_drive
	if [[ $explicit_dest == 1 && $DEST != "$CLOUD_ROOT" && $DEST != "$CLOUD_ROOT"/* ]]; then
		physical_dir "$DEST" || return 1
		[[ $DEST != / && ! $DEST -ef $HOME ]] || return 1
		# Reject aliases of CloudStorage on case-insensitive volumes.
		local ancestor="$DEST"
		while [[ -n $ancestor ]]; do
			[[ ! $ancestor -ef $CLOUD_ROOT ]] || return 1
			ancestor="${ancestor%/*}"
		done
		return 0
	fi
	if [[ $explicit_dest == 1 && $DEST == "$CLOUD_ROOT"/* ]]; then
		local rel_dest="${DEST#"$CLOUD_ROOT"/}"
		local dest_account="${rel_dest%%/*}"
		drive_root="$CLOUD_ROOT/$dest_account"
	elif [[ $drive_root == "$CLOUD_ROOT" ]]; then
		accounts=("$CLOUD_ROOT"/GoogleDrive-*)
		[[ ${#accounts[@]} == 1 ]] || return 1
		drive_root="${accounts[0]}"
	fi
	[[ ${drive_root%/*} == "$CLOUD_ROOT" && ${drive_root##*/} == GoogleDrive-?* ]] || return 1
	my_drive="$drive_root/My Drive"
	DEST="${DEST:-$my_drive/HomeBackup}"
	[[ $DEST == "$my_drive"/* ]] || return 1
	physical_dir "$drive_root" && physical_dir "$my_drive" && physical_dir "$DEST" &&
		drive_item "$my_drive" && drive_item "$DEST"
}

verify_destination || {
	echo "ERROR: Cannot verify backup destination; no transfer attempted." >&2
	exit 1
}

# rsync setup
# -E is omitted for the Google Drive destination only. /usr/bin/rsync on macOS is
# openrsync, whose extended-attribute path reads phantom AppleDouble ._* sidecars
# that do not exist, failing with "Resource deadlock avoided" / "empty link" on
# nearly every file (33,645 errors and a non-zero exit in a single week).
#
# TRADEOFF: -a alone does NOT copy extended attributes or resource forks; -aE does
# (verified 2026-11-16). That loss is acceptable for Google Drive, which does not
# preserve macOS xattrs or resource forks anyway, so -E bought no durable fidelity
# there while costing a clean exit status. A local/APFS destination (--dest) DOES
# preserve them, so -E is retained for non-cloud destinations to avoid silently
# downgrading those backups.
#
# Cloud detection uses the verified File Provider root (~/Library/CloudStorage)
# rather than matching directory names, so a local path that merely contains
# "Dropbox" or "GoogleDrive" is still treated as local and keeps -E.
# Override with BACKUP_PRESERVE_XATTRS=1 (force -E) or 0 (force off).
RSYNC=(/usr/bin/rsync -a --ignore-errors --partial --human-readable --stats)
preserve_xattrs="${BACKUP_PRESERVE_XATTRS:-auto}"
# Resolve the cloud root once so the comparison is against a real absolute path
# rather than a literal "$HOME/..." string that would never match.
case "$preserve_xattrs" in
auto)
	case "$DEST" in
	"$CLOUD_ROOT"/*) preserve_xattrs=0 ;; # cloud: xattrs not preserved remotely
	*) preserve_xattrs=1 ;;
	esac
	;;
0 | 1) : ;; # explicit override
*)
	echo "WARNING: BACKUP_PRESERVE_XATTRS='$preserve_xattrs' is not auto/0/1; using auto." >&2
	case "$DEST" in
	"$CLOUD_ROOT"/*) preserve_xattrs=0 ;;
	*) preserve_xattrs=1 ;;
	esac
	;;
esac
if [[ $preserve_xattrs == "1" ]]; then
	RSYNC+=(-E)
fi

if [[ -f $EXCLUDES_FILE ]]; then
	echo "Using exclusions from: $EXCLUDES_FILE"
	RSYNC+=(--exclude-from="$EXCLUDES_FILE")
else
	echo "⚠️  WARNING: Excludes file not found at $EXCLUDES_FILE"
	echo "🔒 Applying DEFAULT SECURITY EXCLUSIONS to protect sensitive data..."

	# Critical security exclusions (fallback)
	RSYNC+=(
		--exclude='.ssh/id_*'
		--exclude='.ssh/*.pem'
		--exclude='.ssh/authorized_keys'
		--exclude='.aws/credentials'
		--exclude='.netrc'
		--exclude='.gemini/'
		--exclude='.env'
		--exclude='.bash_history'
		--exclude='.zsh_history'
		--exclude='.fish_history'
		--exclude='node_modules/'
		--exclude='.git/'
		--exclude='.DS_Store'
	)
fi

if [[ $DELETE -eq 1 ]]; then
	RSYNC+=(--delete-after)
fi

if [[ $DRY_RUN -eq 1 ]]; then
	RSYNC+=(--dry-run)
	echo "=========================================="
	echo "DRY RUN MODE - No changes will be made"
	echo "=========================================="
fi

require_path() {
	local p="$1"
	if [[ ! -e $p ]]; then
		echo "Skipping missing path: $p" >&2
		return 1
	fi
	return 0
}

# Define Backup Sets
CORE_LIGHT=(
	"$HOME/Documents"
	"$HOME/Desktop"
	"$HOME/Scripts"
	"$HOME/Backups" # Assuming small local backups
)

CORE_FULL=(
	"${CORE_LIGHT[@]}"
	"$HOME/Downloads"
	"$HOME/Pictures"
	"$HOME/Movies"
	"$HOME/Public"
	"$HOME/Applications"
	"$HOME/CloudMedia"
	"$HOME/FontBase"
)

DOTFILES=(
	"$HOME/.bashrc"
	"$HOME/.gitconfig"
	"$HOME/.zshrc"
	"$HOME/.aws"
	"$HOME/.cargo"
	"$HOME/.config"
	"$HOME/.filebot"
	"$HOME/.gemini"
	"$HOME/.jules"
	"$HOME/.local"
	"$HOME/.vscode-R"
	"$HOME/.warp"
	"$HOME/.ssh" # Be careful with this, but usually good to back up
)

run_rsync_relative() {
	local label="$1"
	shift
	local -a items=("${@}")

	echo ""
	echo "==> Backing up ($MODE): $label"
	echo ""

	local -a existing=()
	for p in "${items[@]}"; do
		if require_path "$p"; then
			existing+=("$p")
		fi
	done

	if [[ ${#existing[@]} -eq 0 ]]; then
		echo "No paths exist for $label; skipping." >&2
		return 0
	fi

	# The provider may have changed between the core and dotfiles legs.
	verify_destination || {
		echo "ERROR: Backup destination changed." >&2; return 1
	}
	set +e
	"${RSYNC[@]}" --relative "${existing[@]}" "$DEST/"
	local rc=$?
	set -e

	if [[ $rc -eq 0 ]]; then
		echo "✅ $label backup completed successfully"
	elif [[ $rc -eq 23 ]]; then
		# rsync 23 is "partial transfer due to error", not a benign AppleDouble
		# condition. Treat it as a failure so an incomplete backup cannot report
		# success. (24, vanished files, remains a normal warning.)
		echo "⚠️  $label backup completed with PARTIAL TRANSFER (code 23)" >&2
		return 23
	elif [[ $rc -eq 24 ]]; then
		echo "⚠️  $label backup completed with vanished files (code 24 - normal)"
	else
		echo "❌ $label backup failed with exit code: $rc" >&2
		return $rc
	fi
	return 0
}

BACKUP_ERRORS=0

echo "Starting Google Drive Backup ($MODE)..."
echo "Destination: $DEST"

if [[ $MODE == "full" ]]; then
	run_rsync_relative "Full Core" "${CORE_FULL[@]}" || BACKUP_ERRORS=$((BACKUP_ERRORS + 1))
else
	run_rsync_relative "Light Core" "${CORE_LIGHT[@]}" || BACKUP_ERRORS=$((BACKUP_ERRORS + 1))
fi

# Always backup dotfiles
run_rsync_relative "Dotfiles" "${DOTFILES[@]}" || BACKUP_ERRORS=$((BACKUP_ERRORS + 1))

echo ""
echo "=========================================="
if [[ $BACKUP_ERRORS -eq 0 ]]; then
	echo "✅ Google Drive Backup ($MODE) completed successfully!"
else
	echo "⚠️  Backup completed with $BACKUP_ERRORS errors"
fi
echo "=========================================="

# Propagate failure to launchd. Without this the script exits 0 even when every
# rsync leg failed, so `launchctl` reports success and health_check.sh sees
# "Launch agents: All running normally" while backups are silently broken.
if [[ $BACKUP_ERRORS -gt 0 ]]; then
	exit 1
fi
exit 0
