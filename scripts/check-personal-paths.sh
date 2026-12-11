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
pattern="/Users/[[:alnum:]_][[:alnum:]_.@-]*([]/[:space:]\"'\`:,;)}<>]|$)"
matches="$(mktemp 2>/dev/null || mktemp -t 'personal-paths')"
trap 'rm -f "$matches"' EXIT

scan_status=0
git grep --no-color -I --full-name -n -o -z -E "$@" -e "$pattern" -- :/ >"$matches" || scan_status=$?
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
	case "$match" in
	# Shared is a macOS system directory, not an account.
	/Users/Shared | /Users/Shared[![:alnum:]_.@-]) continue ;;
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
