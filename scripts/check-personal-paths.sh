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
boundary="[]/[:space:]\"'\`:,;)}<>]"
pattern="/Users/[[:alnum:]_][[:alnum:]_.@-]*(\\\\*$boundary|$)"
repo_root="$(git rev-parse --show-toplevel)"
cd -- "$repo_root"
matches="$(mktemp 2>/dev/null || mktemp -t 'personal-paths')"
trap 'rm -f "$matches"' EXIT

grep_paths() {
	# Scan text only: binary data and LFS payloads are outside this guard's scope.
	git --literal-pathspecs grep --no-color -I --full-name -n -o -z -E -e "$pattern" "$@"
}

scan_staged() {
	local path paths=()
	# Collect paths from the commit's index, including alternate indexes used by
	# partial commits. Disable rename detection so the destination is an addition.
	git diff --cached --name-only --no-renames --diff-filter=AMT -z -- >"$matches" || return 2
	[[ -s $matches ]] || return 1
	while IFS= read -r -d '' path; do
		paths+=("$path")
	done <"$matches"
	grep_paths --cached -- "${paths[@]}" >"$matches"
}

scan_status=0
if [[ ${1:-} == --cached ]]; then
	scan_staged || scan_status=$?
else
	grep_paths -- >"$matches" || scan_status=$?
fi
case "$scan_status" in
1) exit 0 ;; # no matches
0) ;;
*)
	printf 'Could not scan tracked files for personal paths.\n' >&2
	exit 2
	;;
esac

failed=0
while IFS= read -r -d '' filename; do
	if ! IFS= read -r -d '' line_number || ! IFS= read -r match; then
		printf 'Unexpected output from the personal path scan.\n' >&2
		exit 2
	fi
	account="${match#/Users/}"
	case "${account%%[![:alnum:]_.@-]*}" in
	# Shared is a macOS system directory, not an account.
	Shared) continue ;;
	*)
		printf '%q:%s: personal home path\n' "$filename" "$line_number" >&2
		failed=1
		;;
	esac
done <"$matches"

if [[ $failed -ne 0 ]]; then
	printf 'Use a home-relative or checkout-relative path instead.\n' >&2
fi
exit "$failed"
