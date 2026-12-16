#!/bin/bash
# Enforce strict mode on runnable bash scripts.
#
# A script is in scope when line 1 is a bash shebang (#!/bin/bash,
# #!/usr/bin/env bash, or an equivalent `bash` interpreter). The executable
# bit is not required. sh, zsh, and extensionless files with no bash shebang
# are ignored.
#
# Out of scope (not listed as exceptions):
# - path component lib, libs, archive, or archived (sourced libraries and
#   retired copies)
# - vendored mole trees
# - sourced snippets configs/op/plugins.sh and github-copilot.sh (`set` there
#   would leak into the caller, or the file returns after a load guard)
#
# Strict mode must appear in the preamble: the first 80 physical lines, and
# before the first function definition. Equivalent forms count, including
# separate `set -e`, `set -u`, and `set -o pipefail` / `-o errexit` /
# `-o nounset`. A later `set +e` or `set +o errexit` in that window clears
# the flag. `set` inside a function does not count.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXCEPTIONS_FILE="${REPO_ROOT}/tests/bash_strict_mode_exceptions.txt"
STRICT_PREAMBLE_LINES=80

errexit=0
nounset=0
pipefail=0
PASS_COUNT=0
FAIL_COUNT=0

pass() {
	PASS_COUNT=$((PASS_COUNT + 1))
}

fail() {
	FAIL_COUNT=$((FAIL_COUNT + 1))
	printf 'FAIL: %s\n' "$1"
}

set_flag() {
	local name="$1"
	local sign="$2"
	local value=0
	if [[ $sign == "+" ]]; then
		value=1
	fi
	case "$name" in
	errexit) errexit=$value ;;
	nounset) nounset=$value ;;
	pipefail) pipefail=$value ;;
	*) ;;
	esac
}

apply_o_flag() {
	local sign="$1"
	local name="$2"
	case "$name" in
	errexit | nounset | pipefail) set_flag "$name" "$sign" ;;
	*) ;;
	esac
}

# Return 2 when `o` in a flag cluster needs the next token (set -euo pipefail).
apply_cluster() {
	local sign="$1"
	local cluster="$2"
	local k=0
	local char=""
	while ((k < ${#cluster})); do
		char="${cluster:k:1}"
		case "$char" in
		e) set_flag errexit "$sign" ;;
		u) set_flag nounset "$sign" ;;
		o) return 2 ;;
		*) ;;
		esac
		k=$((k + 1))
	done
	return 0
}

apply_set_line() {
	local line="$1"
	local -a tokens=()
	local i=0
	local n=0
	local token=""
	local cluster_rc=0
	# Drop a trailing comment. Strict-mode lines do not quote '#'.
	line="${line%%#*}"
	read -r -a tokens <<<"$line"
	n=${#tokens[@]}
	i=1
	while ((i < n)); do
		token="${tokens[$i]}"
		case "$token" in
		--)
			break
			;;
		-o)
			i=$((i + 1))
			apply_o_flag "+" "${tokens[$i]:-}"
			;;
		+o)
			i=$((i + 1))
			apply_o_flag "-" "${tokens[$i]:-}"
			;;
		-*)
			cluster_rc=0
			apply_cluster "+" "${token#-}" || cluster_rc=$?
			if [[ $cluster_rc -eq 2 ]]; then
				i=$((i + 1))
				apply_o_flag "+" "${tokens[$i]:-}"
			fi
			;;
		+*)
			cluster_rc=0
			apply_cluster "-" "${token#+}" || cluster_rc=$?
			if [[ $cluster_rc -eq 2 ]]; then
				i=$((i + 1))
				apply_o_flag "-" "${tokens[$i]:-}"
			fi
			;;
		*) ;;
		esac
		i=$((i + 1))
	done
}

is_function_def() {
	local line="$1"
	[[ $line =~ ^function[[:space:]]+[A-Za-z_][A-Za-z0-9_]* ]] && return 0
	[[ $line =~ ^[A-Za-z_][A-Za-z0-9_]*[[:space:]]*\( ]] && return 0
	return 1
}

file_is_strict() {
	local path="$1"
	local n=0
	local line=""
	local trimmed=""
	errexit=0
	nounset=0
	pipefail=0
	while IFS= read -r line || [[ -n $line ]]; do
		n=$((n + 1))
		if ((n > STRICT_PREAMBLE_LINES)); then
			break
		fi
		line="${line%$'\r'}"
		trimmed="${line#"${line%%[![:space:]]*}"}"
		if [[ -z $trimmed || $trimmed == "#"* ]]; then
			continue
		fi
		if is_function_def "$trimmed"; then
			break
		fi
		if [[ $trimmed =~ ^set([[:space:]]|$) ]]; then
			apply_set_line "$trimmed"
		fi
	done <"$path"
	[[ $errexit -eq 1 && $nounset -eq 1 && $pipefail -eq 1 ]]
}

is_bash_script() {
	local path="$1"
	local line=""
	[[ -f $path ]] || return 1
	IFS= read -r line <"$path" || true
	line="${line%$'\r'}"
	[[ $line == '#!'* ]] || return 1
	[[ $line =~ (^|[[:space:]/=])bash([[:space:]]|$) ]]
}

is_out_of_scope() {
	local path="$1"
	local part=""
	local -a parts=()
	case "$path" in
	configs/op/plugins.sh | github-copilot.sh) return 0 ;;
	configs/.config/mole/* | archive/mole-distribution/*) return 0 ;;
	mole.* | */mole.*) return 0 ;;
	esac
	IFS=/ read -r -a parts <<<"$path"
	for part in "${parts[@]}"; do
		case "$part" in
		lib | libs | archive | archived) return 0 ;;
		esac
	done
	return 1
}

self_test_parser() {
	local tmp=""
	tmp="$(mktemp -d)"
	# shellcheck disable=SC2064
	trap "rm -rf '${tmp}'" RETURN

	cat >"${tmp}/combined" <<'EOF'
#!/bin/bash
set -euo pipefail
EOF
	cat >"${tmp}/errtrace" <<'EOF'
#!/bin/bash
set -Eeuo pipefail
EOF
	cat >"${tmp}/separate" <<'EOF'
#!/bin/bash
set -e
set -u
set -o pipefail
EOF
	cat >"${tmp}/longopts" <<'EOF'
#!/bin/bash
set -o errexit
set -o nounset
set -o pipefail
EOF
	cat >"${tmp}/split" <<'EOF'
#!/bin/bash
set -eu -o pipefail
EOF
	cat >"${tmp}/reenable" <<'EOF'
#!/bin/bash
set +e
set -euo pipefail
EOF
	cat >"${tmp}/missing-u" <<'EOF'
#!/bin/bash
set -eo pipefail
EOF
	cat >"${tmp}/inside-fn" <<'EOF'
#!/bin/bash
enable_strict() {
	set -euo pipefail
}
EOF
	cat >"${tmp}/cleared" <<'EOF'
#!/bin/bash
set -euo pipefail
set +e
EOF
	cat >"${tmp}/cleared-o" <<'EOF'
#!/bin/bash
set -euo pipefail
set +o errexit
EOF
	cat >"${tmp}/not-a-command" <<'EOF'
#!/bin/bash
echo "set -euo pipefail"
EOF
	cat >"${tmp}/errtrace-only" <<'EOF'
#!/bin/bash
set -Euo pipefail
EOF
	# 81st physical line is past the preamble window.
	{
		echo '#!/bin/bash'
		local i
		for i in $(seq 1 80); do
			echo '# pad'
		done
		echo 'set -euo pipefail'
	} >"${tmp}/too-late"

	{
		echo '#!/bin/bash'
		echo 'set -euo pipefail'
		echo 'usage() { :; }'
	} >"${tmp}/before-fn"

	if file_is_strict "${tmp}/combined"; then pass "combined flags"; else fail "combined flags"; fi
	if file_is_strict "${tmp}/errtrace"; then pass "Eeuo"; else fail "Eeuo"; fi
	if file_is_strict "${tmp}/separate"; then pass "separate sets"; else fail "separate sets"; fi
	if file_is_strict "${tmp}/longopts"; then pass "long options"; else fail "long options"; fi
	if file_is_strict "${tmp}/split"; then pass "set -eu -o pipefail"; else fail "set -eu -o pipefail"; fi
	if file_is_strict "${tmp}/reenable"; then pass "re-enable after +e"; else fail "re-enable after +e"; fi
	if file_is_strict "${tmp}/before-fn"; then pass "set before function"; else fail "set before function"; fi
	if file_is_strict "${tmp}/missing-u"; then fail "missing nounset was accepted"; else pass "missing nounset rejected"; fi
	if file_is_strict "${tmp}/inside-fn"; then fail "set inside function was accepted"; else pass "set inside function rejected"; fi
	if file_is_strict "${tmp}/cleared"; then fail "set +e was ignored"; else pass "set +e clears errexit"; fi
	if file_is_strict "${tmp}/cleared-o"; then fail "set +o errexit was ignored"; else pass "set +o errexit clears errexit"; fi
	if file_is_strict "${tmp}/not-a-command"; then fail "quoted set was accepted"; else pass "quoted set rejected"; fi
	if file_is_strict "${tmp}/errtrace-only"; then fail "errtrace was treated as errexit"; else pass "errtrace is not errexit"; fi
	if file_is_strict "${tmp}/too-late"; then fail "set past the preamble was accepted"; else pass "set past the preamble rejected"; fi

	trap - RETURN
	rm -rf "${tmp}"
}

declare -A EXCEPTIONS=()

load_exceptions() {
	local line=""
	local path=""
	local reason=""
	[[ -f $EXCEPTIONS_FILE ]] || {
		fail "missing ${EXCEPTIONS_FILE}"
		return 1
	}
	while IFS= read -r line || [[ -n $line ]]; do
		line="${line%$'\r'}"
		[[ -z $line || $line == "#"* ]] && continue
		path="${line%%$'\t'*}"
		reason="${line#*$'\t'}"
		if [[ $path == "$line" || -z $reason ]]; then
			fail "exception needs a tab and a reason: ${line}"
			continue
		fi
		if [[ -n ${EXCEPTIONS[$path]+x} ]]; then
			fail "duplicate exception: ${path}"
			continue
		fi
		EXCEPTIONS["$path"]="$reason"
	done <"$EXCEPTIONS_FILE"
}

check_exceptions() {
	local path=""
	local reason=""
	for path in "${!EXCEPTIONS[@]}"; do
		reason="${EXCEPTIONS[$path]}"
		if [[ -z $reason ]]; then
			fail "exception has an empty reason: ${path}"
			continue
		fi
		if [[ ! -f ${REPO_ROOT}/${path} ]]; then
			fail "exception path is missing: ${path}"
			continue
		fi
		if is_out_of_scope "$path"; then
			fail "exception is out of scope (exclude it in the checker instead): ${path}"
			continue
		fi
		if ! is_bash_script "${REPO_ROOT}/${path}"; then
			fail "exception is not a bash script: ${path}"
			continue
		fi
		if file_is_strict "${REPO_ROOT}/${path}"; then
			fail "exception already has strict mode; remove it: ${path}"
		fi
	done
}

scan_repo() {
	local path=""
	local checked=0
	if ! git -C "$REPO_ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
		fail "not a git checkout; cannot list tracked scripts"
		return 1
	fi
	while IFS= read -r -d '' path; do
		[[ -n $path ]] || continue
		is_bash_script "${REPO_ROOT}/${path}" || continue
		is_out_of_scope "$path" && continue
		if [[ -n ${EXCEPTIONS[$path]+x} ]]; then
			continue
		fi
		checked=$((checked + 1))
		if ! file_is_strict "${REPO_ROOT}/${path}"; then
			fail "missing strict mode: ${path}"
		fi
	done < <(git -C "$REPO_ROOT" ls-files -z)
	if [[ $checked -eq 0 ]]; then
		fail "scanned zero bash scripts"
	else
		printf 'scanned %s bash scripts\n' "$checked"
		pass "scanned ${checked} bash scripts"
	fi
}

main() {
	self_test_parser
	load_exceptions
	check_exceptions
	scan_repo
	if [[ $FAIL_COUNT -ne 0 ]]; then
		printf '%s failing check(s), %s passing\n' "$FAIL_COUNT" "$PASS_COUNT"
		exit 1
	fi
	printf 'PASS: bash strict mode (%s checks)\n' "$PASS_COUNT"
}

main "$@"
