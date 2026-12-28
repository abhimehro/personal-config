#!/usr/bin/env bash
# Reject literal macOS account directories in tracked text without logging them.
set -euo pipefail

case "$#:${1:-}" in
1:--cached | 0:) ;;
*)
	printf 'Usage: %s [--cached]\n' "${0##*/}" >&2
	exit 2
	;;
esac

# Match bare homes as well as paths beneath them. Do not match shell variables,
# globs, placeholder components, or an account-like prefix of a longer name.
# Encoded values can escape a closing quote or another delimiter.
boundary="[]/[:space:]\"'\`:,;)}<>&|]"
pattern="/Users/[[:alnum:]_][[:alnum:]_.@-]*(\\\\*$boundary|$)"
repo_root="$(git rev-parse --show-toplevel)"
cd -- "$repo_root"
scratch="$(mktemp -d 2>/dev/null || mktemp -d -t 'personal-paths')"
matches="$scratch/matches"
trap 'rm -f "$matches" "$scratch/index"; rmdir "$scratch"' EXIT
failed=0

scan_text() {
	local link=$1 filename line_number match account status=0
	shift
	# Scan text only: binary data and LFS payloads are outside this guard's scope.
	# Keep the NUL-delimited filename/line format independent of grep.column.
	# Match account paths case-insensitively, like a default macOS volume.
	git --literal-pathspecs grep --no-color --no-column -I -i --full-name -n -o -z -E -e "$pattern" "$@" >"$matches" || status=$?
	case "$status" in
	1) return 0 ;; # no matches
	0) ;;
	*)
		printf 'Could not scan tracked files for personal paths.\n' >&2
		exit 2
		;;
	esac
	while IFS= read -r -d '' filename; do
		if ! IFS= read -r -d '' line_number || ! IFS= read -r match; then
			printf 'Unexpected output from the personal path scan.\n' >&2
			exit 2
		fi
		account="${match#/*/}"
		# Shared is a macOS system directory, not an account.
		[[ ${account%%[![:alnum:]_.@-]*} == [Ss][Hh][Aa][Rr][Ee][Dd] ]] && continue
		printf '%q:%s: personal home path\n' "${link:-$filename}" "$line_number" >&2
		failed=1
	done <"$matches"
}

scan_links() {
	# git grep ignores symlinks. Search the stored blob by object ID, never
	# the file it points to, and report only the link's repository path.
	local entry oid
	git --literal-pathspecs ls-files --stage -z -- "$@" >"$scratch/index"
	while IFS= read -r -d '' entry; do
		[[ $entry == '120000 '* ]] || continue
		oid=${entry#* }
		scan_text "${entry#*$'\t'}" "${oid%% *}" --
	done <"$scratch/index"
}

scan_staged() {
	local path paths=()
	# Collect paths from the commit's index, including alternate indexes used by
	# partial commits. Disable rename detection so the destination is an addition.
	git diff --cached --name-only --no-renames --diff-filter=AMT -z -- >"$matches"
	[[ -s $matches ]] || return 0
	while IFS= read -r -d '' path; do
		paths+=("$path")
	done <"$matches"
	scan_text '' --cached -- "${paths[@]}"
	scan_links "${paths[@]}"
}

if [[ ${1:-} == --cached ]]; then
	scan_staged
else
	scan_text '' --
	scan_links
fi

if [[ $failed -ne 0 ]]; then
	printf 'Use a home-relative or checkout-relative path instead.\n' >&2
fi
exit "$failed"
