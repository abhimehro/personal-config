#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$SCRIPT_DIR/../lib/destructive_ops.sh"
destructive_parse_preview_args "$@"
destructive_normalize_dry_run

BACKUP_DIR="$HOME/Backups"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_NAME="documents_backup_$TIMESTAMP"
FULL_BACKUP_PATH="$BACKUP_DIR/$BACKUP_NAME"

# Archive basenames are restricted to our timestamp format before line-based
# sorting. cd inside the subshell so a HOME containing spaces/newlines is safe.
prune_backups() (
	local keep="$1" archive count=0
	[[ -d $BACKUP_DIR ]] || return 0
	cd "$BACKUP_DIR" || return 1
	shopt -s nullglob
	local archives=(documents_backup_[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]_[0-9][0-9][0-9][0-9][0-9][0-9].tar.gz)
	if [[ -z ${archives[*]-} ]] || ((${#archives[@]} <= keep)); then
		return 0
	fi
	# shellcheck disable=SC2012  # Timestamp-only basenames cannot contain newlines.
	ls -1td -- "${archives[@]}" | while IFS= read -r archive; do
		[[ -f $archive && ! -L $archive ]] || continue
		count=$((count + 1))
		if ((count > keep)); then
			destructive_remove -f "$BACKUP_DIR/$archive" || return 1
		fi
	done
)

if destructive_is_dry_run; then
	printf '[DRY RUN] Would back up documents and settings to %q and keep the latest 5 archives\n' "$FULL_BACKUP_PATH.tar.gz"
	# Reserve a slot for a new archive if today's target does not exist yet.
	keep=5
	[[ -f $FULL_BACKUP_PATH.tar.gz ]] || keep=4
	prune_backups "$keep"
	exit 0
fi

echo "💾 Starting Document Backup..."
echo "=================================="

mkdir -p "$BACKUP_DIR"
# Never write into a staging tree left by another run.
mkdir -m 700 -- "$FULL_BACKUP_PATH"

echo "📁 Backup location: $FULL_BACKUP_PATH"
echo ""

backup_directory() {
	local source_dir="$1" staged_dir="$FULL_BACKUP_PATH/$2"
	local pending file_count
	local excludes=(--exclude=.DS_Store '--exclude=*.tmp')
	if [[ ! -d $source_dir ]]; then
		echo "   ⚠️  Directory $source_dir not found, skipping"
		return 0
	fi
	echo "📂 Backing up $source_dir..."
	if ! mkdir -p -- "$staged_dir" ||
		! rsync -a "${excludes[@]}" -- "$source_dir/" "$staged_dir/" >/dev/null; then
		printf 'ERROR: copy failed for %q\n' "$source_dir" >&2
		return 1
	fi
	# A checksum comparison with the same exclusions catches missing, changed,
	# and extra staged entries before retention can discard a good archive.
	if ! pending=$(rsync -ac --dry-run --delete --itemize-changes "${excludes[@]}" -- "$source_dir/" "$staged_dir/") ||
		[[ -n $pending ]]; then
		printf 'ERROR: staged backup did not verify for %q\n' "$source_dir" >&2
		return 1
	fi
	file_count=$(find "$staged_dir" -type f -print0 | LC_ALL=C tr -cd '\000' | wc -c) || return 1
	echo "   ✅ $((file_count)) staged files verified"
}

copy_backup_file() {
	local backup_source="$1" backup_dest="$2"
	if [[ -f $backup_source ]]; then
		cp -- "$backup_source" "$backup_dest/" && cmp -s -- "$backup_source" "$backup_dest/${backup_source##*/}"
	fi
}

copy_failed=0
# Core folders
backup_directory "$HOME/Documents" "Documents" || copy_failed=1
backup_directory "$HOME/Desktop" "Desktop" || copy_failed=1
backup_directory "$HOME/Scripts" "Scripts" || copy_failed=1

echo ""
echo "⚙️  Backing up application preferences..."

# Raycast settings
if [ -d "$HOME/Library/Application Support/com.raycast.macos" ]; then
	backup_directory "$HOME/Library/Application Support/com.raycast.macos" "AppData/Raycast" || copy_failed=1
fi

# SSH keys (public + config only)
if [ -d "$HOME/.ssh" ]; then
	echo "🔑 Backing up SSH config and public keys..."
	mkdir -p "$FULL_BACKUP_PATH/Config/ssh"
	for key_file in "$HOME/.ssh/config" "$HOME/.ssh/"*.pub; do
		copy_backup_file "$key_file" "$FULL_BACKUP_PATH/Config/ssh" || copy_failed=1
	done
fi

# Git configuration
if [ -f "$HOME/.gitconfig" ]; then
	echo "🌿 Backing up Git configuration..."
	mkdir -p "$FULL_BACKUP_PATH/Config"
	copy_backup_file "$HOME/.gitconfig" "$FULL_BACKUP_PATH/Config" || copy_failed=1
fi

# Shell configurations
echo "🐚 Backing up shell configurations..."
mkdir -p "$FULL_BACKUP_PATH/Config/shell"
for config_file in .zshrc .bashrc .bash_profile .profile .vimrc .tmux.conf; do
	copy_backup_file "$HOME/$config_file" "$FULL_BACKUP_PATH/Config/shell" || copy_failed=1
done

if ((copy_failed)); then
	printf 'ERROR: backup copy failed or could not be verified; retaining uncompressed staging at %q\n' "$FULL_BACKUP_PATH" >&2
	exit 1
fi

# Create compressed archive
echo ""
echo "📦 Creating compressed archive..."
cd "$BACKUP_DIR"
archive_path="$FULL_BACKUP_PATH.tar.gz"
archive_tmp=""
# Keep the partial archive out of the retention glob, including on interruption.
trap 'if [[ -n $archive_tmp ]]; then rm -f -- "$archive_tmp"; fi' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if ! archive_tmp=$(mktemp "$BACKUP_DIR/.documents_backup.XXXXXXXX"); then
	printf 'ERROR: could not stage archive; keeping uncompressed backup at %q\n' "$FULL_BACKUP_PATH" >&2
	exit 1
fi
if ! tar -czf "$archive_tmp" "$BACKUP_NAME" || [[ ! -s $archive_tmp || -d $archive_path ]] ||
	! mv -f -- "$archive_tmp" "$archive_path"; then
	printf 'ERROR: could not publish archive; keeping uncompressed backup at %q\n' "$FULL_BACKUP_PATH" >&2
	exit 1
fi
archive_tmp=""
destructive_rm_rf "$FULL_BACKUP_PATH"
archive_size=$(du -sh "$archive_path" | cut -f1)
echo "   ✅ Archive created: ${BACKUP_NAME}.tar.gz ($archive_size)"

# Only retire prior backups once the new archive has been published.
echo "🧹 Cleaning up old backups (keeping latest 5)..."
prune_backups 5

echo ""
echo "=================================="
echo "✅ Backup completed successfully!"
echo "📊 Backup summary:"
echo "   📁 Location: $BACKUP_DIR"
echo "   📦 Latest: ${BACKUP_NAME}.tar.gz"
echo "   📈 Total backups: $(ls -1 "$BACKUP_DIR"/documents_backup_*.tar.gz 2>/dev/null | wc -l | xargs)"
echo "   💾 Total backup size: $(du -sh "$BACKUP_DIR" 2>/dev/null | cut -f1)"
echo "🕐 Completed at: $(date)"
