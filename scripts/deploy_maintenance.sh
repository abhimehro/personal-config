#!/usr/bin/env bash
#
# Deploy Maintenance - Copy tracked maintenance files to the live install dir
#
# ~/Library/Maintenance is where launchd agents execute from. It must NOT be a
# symlink into the repo: a symlink makes the live scripts track whatever branch
# happens to be checked out, so a `git checkout` silently rewrites production
# behaviour with no deploy step. That is how the 60-minute SSH wait window was
# reverted to 30 minutes on 2026-11-16.
#
# This script copies the tracked files into a real directory instead. The repo
# stays the source of truth; the live copy only changes when you run this.
#
# Usage:
#   ./scripts/deploy_maintenance.sh            # deploy
#   ./scripts/deploy_maintenance.sh --check    # report drift, change nothing
#   ./scripts/deploy_maintenance.sh --dry-run  # show what would change
#
# Exit codes: 0 success or no drift, 1 drift found in --check, 2 setup error.

set -Eeuo pipefail

REPO_ROOT="${REPO_ROOT:-"$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"}"
SRC="$REPO_ROOT/maintenance"
DEST="${MAINTENANCE_INSTALL_DIR:-$HOME/Library/Maintenance}"
while [[ $DEST != "/" && $DEST == */ ]]; do
	DEST="${DEST%/}"
done

log() { printf '[INFO] %s\n' "$*"; }
success() { printf '[OK] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*"; }
error() { printf '[ERROR] %s\n' "$*" >&2; }

MODE=deploy
case "${1:-}" in
--check) MODE=check ;;
--dry-run) MODE=dry-run ;;
-h | --help)
	sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
	exit 0
	;;
"") ;;
*)
	error "Unknown argument: $1"
	exit 2
	;;
esac

[[ -d $SRC ]] || {
	error "Source not found: $SRC"
	exit 2
}

# Collect the files to deploy. Runtime state (tmp/, reports/, archive/) is
# excluded: copying it would clobber live logs with whatever the repo holds.
# macOS ships bash 3.2, which has no mapfile, so read into an array manually.
FILES=()
while IFS= read -r rel; do
	[[ -n $rel ]] && FILES+=("$rel")
done < <(
	cd "$SRC" && find . -type f \
		! -path "./tmp/*" ! -path "./reports/*" ! -path "./archive/*" \
		! -name "*.bak" ! -name "*.bak.*" ! -name "*.orig" \
		! -name ".DS_Store" |
		sed 's|^\./||' | sort
)

if [[ ${#FILES[@]} -eq 0 ]]; then
	error "No files found to deploy under $SRC"
	exit 2
fi
# The git index is authoritative for deployed permissions. Bash 3.2 has no
# associative arrays, so keep parallel arrays for the tracked-mode lookup.
if ! git -C "$REPO_ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
	error "Repo root is not a git worktree: $REPO_ROOT"
	exit 2
fi
MODE_PATHS=()
MODE_VALUES=()
while read -r mode _ _ path; do
	MODE_PATHS+=("${path#maintenance/}")
	MODE_VALUES+=("$mode")
done < <(git -C "$REPO_ROOT" ls-files --stage -- maintenance)

want_mode=
mode_for() {
	local rel=$1 i
	for ((i = 0; i < ${#MODE_PATHS[@]}; i++)); do
		if [[ ${MODE_PATHS[$i]} == "$rel" ]]; then
			case ${MODE_VALUES[$i]} in
			100644) want_mode=644 ;;
			100755) want_mode=755 ;;
			*)
				error "Unsupported git mode ${MODE_VALUES[$i]} for maintenance/$rel"
				return 2
				;;
			esac
			return 0
		fi
	done
	error "No git index entry for maintenance/$rel"
	return 2
}

if [[ "$(uname -s)" == "Darwin" ]]; then
	file_mode() { stat -f "%Lp" "$1"; }
else
	file_mode() { stat -c "%a" "$1"; }
fi

# The symlink case is the whole reason this script exists, so call it out.
if [[ -L $DEST ]]; then
	warn "$DEST is a symlink -> $(readlink "$DEST")"
	warn "Live scripts currently track the checked-out branch."
	if [[ $MODE == check ]]; then
		error "Drift: $DEST must be a real directory, not a symlink"
		exit 1
	fi
	if [[ $MODE == dry-run ]]; then
		log "would replace symlink $DEST with a real directory (${#FILES[@]} file(s))"
		exit 0
	fi
	dest_parent="$(dirname "$DEST")"
	dest_base="$(basename "$DEST")"
	tmp_dest="$(mktemp -d "${dest_parent}/${dest_base}.tmp.XXXXXX")"
	trap '[[ -n ${tmp_dest:-} && -d ${tmp_dest:-} ]] && rm -rf "$tmp_dest"' EXIT
	for rel in "${FILES[@]}"; do
		src_file="$SRC/$rel"
		dest_file="$tmp_dest/$rel"
		mkdir -p "$(dirname "$dest_file")"
		mode_for "$rel"
		install -m "$want_mode" "$src_file" "$dest_file"
	done
	rm -f "$DEST"
	mv "$tmp_dest" "$DEST"
	tmp_dest=""
	trap - EXIT
	success "Replaced symlink with a real directory at $DEST (${#FILES[@]} file(s))"
	exit 0
fi

drift=0
changed=0
for rel in "${FILES[@]}"; do
	src_file="$SRC/$rel"
	dest_file="$DEST/$rel"

	mode_for "$rel"
	content_match=0
	mode_match=0
	if [[ -f $dest_file ]] && cmp -s "$src_file" "$dest_file"; then
		content_match=1
	fi
	if [[ -f $dest_file ]]; then
		actual_mode=$(file_mode "$dest_file")
		if [[ $actual_mode == "$want_mode" ]]; then
			mode_match=1
		fi
	fi
	if [[ $content_match -eq 1 && $mode_match -eq 1 ]]; then
		continue
	fi

	drift=$((drift + 1))
	if [[ $MODE == check ]]; then
		if [[ $content_match -eq 1 ]]; then
			warn "drift (mode): $rel"
		else
			warn "drift: $rel"
		fi
		continue
	fi
	if [[ $MODE == dry-run ]]; then
		if [[ $content_match -eq 1 ]]; then
			log "would update (mode): $rel"
		else
			log "would update: $rel"
		fi
		continue
	fi

	mkdir -p "$(dirname "$dest_file")"
	install -m "$want_mode" "$src_file" "$dest_file"
	changed=$((changed + 1))
done

if [[ $MODE == check ]]; then
	if [[ $drift -gt 0 ]]; then
		warn "$drift file(s) differ from the repo"
		exit 1
	fi
	success "Live maintenance tree matches the repo"
	exit 0
fi

if [[ $MODE == dry-run ]]; then
	log "$drift file(s) would change"
	exit 0
fi

success "Deployed $changed file(s) to $DEST"
