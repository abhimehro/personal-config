#!/usr/bin/env bash
# Quarantine only a stranded root .gitnexusrc in a managed clone.
# No fetch, checkout, restore, or clean. Other files are never repaired.
set -euo pipefail

usage() {
	printf 'Usage: %s <clone-dir> [<clone-dir> ...]\n' "$0" >&2
}

[[ $# -ge 1 ]] || {
	usage
	exit 64
}

report() {
	printf 'repair: %s=%s\n' "$1" "$2"
}

repair_clone() {
	local dir="${1%/}" name status branch entry backup
	name="${dir##*/}"
	if [[ -L $dir || -L $dir/.git || ! -d $dir/.git ]]; then
		report "$name" not-a-clone
		return 0
	fi
	status="$(git --no-optional-locks -C "$dir" status --porcelain=v1 --untracked-files=all)" || {
		report "$name" status-unavailable
		return 0
	}
	case "$status" in
	"") report "$name" clean; return 0 ;;
	" M .gitnexusrc") report "$name" gitnexusrc-modified; return 0 ;;
	"?? .gitnexusrc") ;; # Sole visible change; ignored files stay untouched.
	*) report "$name" untracked-files-present; return 0 ;;
	esac
	if [[ ! -f $dir/.gitnexusrc || -L $dir/.gitnexusrc || -L $dir/.git/stranded ]]; then
		report "$name" unsafe-path
		return 0
	fi
	branch="$(git -C "$dir" symbolic-ref --quiet --short HEAD)" || branch=""
	entry="$(git -C "$dir" ls-tree "refs/remotes/origin/$branch" -- .gitnexusrc 2>/dev/null)" || entry=""
	case "$entry" in
	"100644 blob "* | "100755 blob "*) ;;
	*) report "$name" no-tracked-target; return 0 ;;
	esac
	# Reserve a unique destination rather than overwriting a previous backup.
	if mkdir -p "$dir/.git/stranded" &&
		backup="$(mktemp -d "$dir/.git/stranded/repair.XXXXXXXX")" &&
		mv "$dir/.gitnexusrc" "$backup/.gitnexusrc"; then
		report "$name" moved-stranded-gitnexusrc
	else
		report "$name" gitnexusrc-move-failed
	fi
}

for clone in "$@"; do
	repair_clone "$clone"
done
exit 0
