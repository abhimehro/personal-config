#!/bin/bash
#
# Bulk Rename Existing Cloud Media
# Downloads, renames with FileBot, re-uploads with proper names
#
# Usage:
#   ./bulk-rename-cloud.sh           # Interactive mode
#   ./bulk-rename-cloud.sh --dry-run # Preview only
#
set -euo pipefail

SCRIPT_DIR=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve().parent)' "${BASH_SOURCE[0]}")
WORK_DIR="$HOME/CloudMedia/bulk-rename-temp"
LOG_FILE="$HOME/Library/Logs/bulk-rename.log"
CLOUD_SOURCE="gdrive:Media/Movies"
CLOUD_DEST="gdrive:Media/Movies"

DRY_RUN=false
[[ ${1-} == "--dry-run" ]] && DRY_RUN=true

log() {
	echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

if [[ -L $WORK_DIR ]]; then
	echo "Refusing symlinked work directory" >&2
	exit 1
fi
mkdir -p "$WORK_DIR" "$(dirname "$LOG_FILE")"

log "=== Bulk Rename Started ==="
log "Source: $CLOUD_SOURCE"
log "Dry run: $DRY_RUN"

# List files that need renaming (hash-like or numeric names)
echo ""
echo "📋 Scanning for poorly-named files..."
echo ""

# Use one validated snapshot for preview and execution; do not split raw names.
remotes=$(rclone listremotes)
if ! grep -Fxq -- "gdrive:" <<<"$remotes"; then
	log "Missing gdrive remote"
	exit 1
fi
files=$(rclone lsjson "$CLOUD_SOURCE" --files-only --no-modtime --no-mimetype |
	python3 "$SCRIPT_DIR/media_inputs.py" scan-files)
needs_rename() {
	[[ $1 =~ ^[0-9a-f]{20,}.*\.mp4$ ]] ||
		[[ $1 =~ ^[0-9]+_(shd|hd|h).*\.mp4$ ]] ||
		[[ $1 =~ ^master\.m3u8.*\.mp4$ ]]
}

while IFS= read -r file; do
	if needs_rename "$file"; then
		echo "  ⚠️  $file"
	elif [[ $file =~ ^[0-9]+_[0-9]+p.*\.mp4$ ]]; then
		# The original preview flagged these, but never replaced them automatically.
		printf '  ⚠️  %s (manual review only)\n' "$file"
	fi
done <<<"$files"

echo ""
echo "These files have non-descriptive names that Infuse can't match to metadata."
echo ""

if [[ $DRY_RUN == "true" ]]; then
	echo "Dry run complete. Run without --dry-run to process files."
	exit 0
fi

read -r -p "Do you want to attempt automatic renaming? (y/N) "
REPLY=${REPLY:-N}
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
	log "User cancelled"
	exit 0
fi

echo ""
echo "📥 Downloading files for renaming..."
echo "(This may take a while depending on file sizes)"
echo ""

# One private workspace per attempt: failed uploads must not block a retry.
process_one() (
	local file="$1" work local_file temp_out renamed new_name
	log "Processing: $file"
	work=$(mktemp -d "$WORK_DIR/rename.XXXXXXXX")
	trap 'rm -rf -- "$work"' EXIT
	trap 'exit 1' HUP INT TERM
	local_file="$work/$file"
	rclone copy "$CLOUD_SOURCE/$file" "$work/" --progress
	if [[ ! -f $local_file || -L $local_file ]]; then
		log "Unsafe or missing download; leaving the remote file untouched"
		return 0
	fi

	temp_out="$work/renamed"
	mkdir "$temp_out"
	if ! filebot -rename "$local_file" \
		--db TheMovieDB \
		--format "{n} ({y})" \
		--output "$temp_out" \
		-non-strict \
		--action copy 2>&1 | tee -a "$LOG_FILE"; then
		return 0
	fi
	if ! IFS= read -r -d "" renamed < <(find "$temp_out" -type f -name "*.mp4" -print0 -quit) ||
		! python3 "$SCRIPT_DIR/media_inputs.py" name "${renamed##*/}"; then
		log "✗ FileBot couldn't identify: $file"
		return 0
	fi
	new_name="${renamed##*/}"
	if [[ $new_name == "$file" ]]; then
		log "FileBot returned the original name; leaving the remote file untouched"
		return 0
	fi

	log "✓ Identified as: $new_name"
	rclone copy "$renamed" "$CLOUD_DEST/" --progress
	rclone deletefile "$CLOUD_SOURCE/$file"
	log "✓ Replaced on cloud"
)

while IFS= read -r file; do
	if needs_rename "$file"; then
		process_one "$file"
	fi
done <<<"$files"

log "=== Bulk Rename Complete ==="
echo ""
echo "✅ Done! Check ~/Library/Logs/bulk-rename.log for details."
echo "💡 Files that couldn't be identified are still in cloud with original names."
