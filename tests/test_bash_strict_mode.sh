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
	local allow_enable="$3"
	local in_conditional_body="$4"
	local value=0
	# In a conditional body (if/while/until), neither enabling nor disabling strict mode counts.
	if ((in_conditional_body)); then
		return 0
	fi
	if [[ $sign == "+" ]]; then
		# A conditional command may not run, so it cannot establish strict mode.
		((allow_enable)) || return 0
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
	local allow_enable="$3"
	local in_conditional_body="$4"
	case "$name" in
	errexit | nounset | pipefail) set_flag "$name" "$sign" "$allow_enable" "$in_conditional_body" ;;
	*) ;;
	esac
}

# Return 2 when `o` in a flag cluster needs the next token (set -euo pipefail).
apply_cluster() {
	local sign="$1"
	local cluster="$2"
	local allow_enable="$3"
	local in_conditional_body="$4"
	local k=0
	local char=""
	while ((k < ${#cluster})); do
		char="${cluster:k:1}"
		case "$char" in
		e) set_flag errexit "$sign" "$allow_enable" "$in_conditional_body" ;;
		u) set_flag nounset "$sign" "$allow_enable" "$in_conditional_body" ;;
		o) return 2 ;;
		*) ;;
		esac
		k=$((k + 1))
	done
	return 0
}

apply_set_line() {
	local line="$1"
	local allow_enable="$2"
	local in_conditional_body="$3"
	local -a tokens=()
	local i=0
	local n=0
	local token=""
	local cluster_rc=0
	read -r -a tokens <<<"$line"
	n=${#tokens[@]}
	i=1
	while ((i < n)); do
		token="${tokens[$i]}"
		case "$token" in
		-- | - | +)
			break
			;;
		-o)
			i=$((i + 1))
			apply_o_flag "+" "${tokens[$i]:-}" "$allow_enable" "$in_conditional_body"
			;;
		+o)
			i=$((i + 1))
			apply_o_flag "-" "${tokens[$i]:-}" "$allow_enable" "$in_conditional_body"
			;;
		-*)
			cluster_rc=0
			apply_cluster "+" "${token#-}" "$allow_enable" "$in_conditional_body" || cluster_rc=$?
			if [[ $cluster_rc -eq 2 ]]; then
				i=$((i + 1))
				apply_o_flag "+" "${tokens[$i]:-}" "$allow_enable" "$in_conditional_body"
			fi
			;;
		+*)
			cluster_rc=0
			apply_cluster "-" "${token#+}" "$allow_enable" "$in_conditional_body" || cluster_rc=$?
			if [[ $cluster_rc -eq 2 ]]; then
				i=$((i + 1))
				apply_o_flag "-" "${tokens[$i]:-}" "$allow_enable" "$in_conditional_body"
			fi
			;;
		*) break ;;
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

apply_preamble_command() {
	local command="$1" allow_enable="$2" in_conditional_body="$3"
	command="${command#"${command%%[![:space:]]*}"}"
	if is_function_def "$command"; then
		return 1
	fi
	if (( ! ${4:-0} )) && [[ $command =~ ^set([[:space:]]|$) ]]; then
		apply_set_line "$command" "$allow_enable" "$in_conditional_body"
	fi
}

# Heredoc words undergo quote removal without expansion.
unquote_heredoc() {
	local word="$1" quote="" char="" out=""
	while [[ -n $word ]]; do
		char="${word:0:1}"
		word="${word:1}"
		if [[ $char == "$quote" ]]; then
			quote=""
		elif [[ -z $quote && ( $char == "'" || $char == '"' ) ]]; then
			quote="$char"
		elif [[ $char == '\' && ( -z $quote || ( $quote == '"' && ( ${word:0:1} == '\\' || ${word:0:1} == '"' || ${word:0:1} == '$' || ${word:0:1} == '\`' ) ) ) ]]; then
			out+="${word:0:1}"
			word="${word:1}"
		else
			out+="$char"
		fi
	done
	printf '%s' "$out"
}

file_is_strict() {
	local path="$1"
	local n=0 line="" rest="" command="" quote="" char=""
	local heredoc_index=0 operator target fd matched continued="" trailing
	local parens=0 arithmetic_at=-1 may_enable=1 in_pipeline=0
	local control_depth=0
	local in_conditional_body=0
	local -a heredocs=() strip_tabs=() quoted=()
	# A redirection target can concatenate ordinary, quoted and escaped pieces.
	local part_re="[^[:space:];&|<>()'\"\\\\]|'[^']*'|\"([^\"\\\\]|\\\\.)*\"|\\\\."
	local redir_re="^(<<<|<<-|<<|&>>|&>|>>|<>|>&|<&|>\\||[<>])[[:blank:]]*(($part_re)+)"
	errexit=0
	nounset=0
	pipefail=0
	while IFS= read -r line || [[ -n $line ]]; do
		n=$((n + 1))
		if ((n > STRICT_PREAMBLE_LINES)); then
			break
		fi
		line="${line%$'\r'}"
		if [[ ${heredocs[heredoc_index]+x} && -z $quote ]]; then
			if (( ! quoted[heredoc_index] )); then
				line="$continued$line"
				continued=""
				trailing="${line##*[!\\]}"
				if ((${#trailing} % 2)); then
					continued="${line%\\}"
					continue
				fi
			fi
			if [[ ${strip_tabs[heredoc_index]} == "-" ]]; then
				while [[ $line == $'\t'* ]]; do line="${line#$'\t'}"; done
			fi
			if [[ $line == "${heredocs[heredoc_index]}" ]]; then
				heredoc_index=$((heredoc_index + 1))
			fi
			continue
		fi

		# Split simple preamble commands without executing any script text.
		# Keep separators in quotes, groups and redirections intact.
		rest="$line"
		while [[ -n $rest ]]; do
			char="${rest:0:1}"
			if [[ $char == '\' && $quote != "'" ]]; then
				if [[ $rest == '\' ]]; then
					continue 2
				fi
				command+="${rest:0:2}"
				rest="${rest:2}"
				continue
			elif [[ -n $quote ]]; then
				[[ $char == "$quote" ]] && quote=""
			else
				case "$rest" in
				\'* | \"* | \`*) quote="$char" ;;
				'#'*)
					if [[ -z $command || $command == *[[:space:]] ]]; then break; fi
					;;
				'if'* | 'while'* | 'until'*)
					if ((parens == 0)); then
						control_depth=$((control_depth + 1))
						may_enable=0
						in_conditional_body=1
					fi
					;;
				'elif'*)
					if ((parens == 0 && control_depth > 0)); then
						# elif starts a new conditional body
						may_enable=0
						in_conditional_body=1
					fi
					;;
				'else'*)
					if ((parens == 0 && control_depth > 0)); then
						# else branch is an executable path (runs when if condition is false)
						may_enable=1
						in_conditional_body=0
					fi
					;;
				'then'* | 'do'*)
					if ((parens == 0 && control_depth > 0)); then
						# then/do don't change depth, just mark body start
						in_conditional_body=1
						:
					fi
					;;
				'fi'* | 'done'*)
					if ((parens == 0 && control_depth > 0)); then
						control_depth=$((control_depth - 1))
						if ((control_depth == 0)); then
							may_enable=1
							in_conditional_body=0
						fi
					fi
					;;
				'(('*)
					if ((arithmetic_at < 0)); then arithmetic_at=$parens; fi
					parens=$((parens + 2))
					command+='(('
					rest="${rest:2}"
					continue
					;;
				'('*)
					parens=$((parens + 1))
					;;
				')'*)
					if ((parens > 0)); then
						parens=$((parens - 1))
						if ((parens == arithmetic_at)); then arithmetic_at=-1; fi
					fi
					;;
				'<'* | '>'* | '&>'*)
					if ((arithmetic_at < 0)) && [[ $rest =~ $redir_re ]]; then
						matched="${BASH_REMATCH[0]}"
						operator="${BASH_REMATCH[1]}"
						target="${BASH_REMATCH[2]}"
						if [[ $operator == '<<' || $operator == '<<-' ]]; then
							strip_tabs+=("${operator#<<}")
							heredocs+=("$(unquote_heredoc "$target")")
							if [[ $target == "${heredocs[${#heredocs[@]}-1]}" ]]; then quoted+=(0); else quoted+=(1); fi
						fi
						fd="${command##*[[:space:]]}"
						if [[ $operator != '&'* && $fd =~ ^[0-9]+$ ]]; then
							command="${command%"$fd"}"
						fi
						command+=" "
						rest="${rest:${#matched}}"
						continue
					fi
					;;
				';'* | '&'* | '|'*)
					if ((parens == 0)); then
						case "$rest" in
						'||'* | '&&'*)
							apply_preamble_command "$command" "$may_enable" "$in_conditional_body" "$in_pipeline" || break 2
							in_pipeline=0
							may_enable=0
							rest="${rest:2}"
							;;
						'|'*)
							apply_preamble_command "$command" "$may_enable" "$in_conditional_body" 1 || break 2
							in_pipeline=1
							if [[ $rest == '|&'* ]]; then rest="${rest:1}"; fi
							rest="${rest:1}"
							;;
						'&'*)
							apply_preamble_command "$command" "$may_enable" "$in_conditional_body" 1 || break 2
							in_pipeline=0
							((control_depth == 0)) && may_enable=1
							rest="${rest:1}"
							;;
						*)
							apply_preamble_command "$command" "$may_enable" "$in_conditional_body" "$in_pipeline" || break 2
							in_pipeline=0
							((control_depth == 0)) && may_enable=1
							rest="${rest:1}"
							;;
						esac
						command=""
						continue
					fi
					;;
				esac
			fi
			command+="$char"
			rest="${rest:1}"
		done
		if [[ -z $quote ]] && ((parens == 0)); then
			if [[ $command == *[![:space:]]* ]]; then
				apply_preamble_command "$command" "$may_enable" "$in_conditional_body" "$in_pipeline" || break
				in_pipeline=0
				((control_depth == 0)) && may_enable=1
			fi
			command=""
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
	cat >"${tmp}/terminator" <<'EOF'
#!/bin/bash
set -euo pipefail; :
EOF
	cat >"${tmp}/operands" <<'EOF'
#!/bin/bash
set -euo pipefail; set operand +u; set -- +u
EOF
	cat >"${tmp}/invalid-option" <<'EOF'
#!/bin/bash
set -euo pipefail-extra; :
EOF
	cat >"${tmp}/heredocs" <<'EOF'
#!/bin/bash
set -euo pipefail
cat <<'ONE' <<-\TWO
set +e
ONE
	set +o pipefail
	TWO
echo 'text; set +e' # ; set +u
cat <<< 'set +u'
EOF
	cat >"${tmp}/heredoc-only" <<'EOF'
#!/bin/bash
cat <<EOF_BODY
set -euo pipefail
EOF_BODY
EOF
	cat >"${tmp}/after-heredoc" <<'EOF'
#!/bin/bash
set -euo pipefail
cat <<EOF_BODY
some text
EOF_BODY
set +u
EOF
	cat >"${tmp}/subshell" <<'EOF'
#!/bin/bash
value=$(printf text; set -euo pipefail; :)
EOF
	cat >"${tmp}/arithmetic" <<'EOF'
#!/bin/bash
value=$((1 << 2))
set -euo pipefail
EOF
	cat >"${tmp}/redirection" <<'EOF'
#!/bin/bash
set 2>/dev/null > "/tmp/out file" -euo pipefail
EOF
	cat >"${tmp}/literal-delimiter" <<'EOF'
#!/bin/bash
set -euo pipefail
cat <<'E"OF'
set -u
E"OF
set +u
EOF
	cat >"${tmp}/conditional" <<'EOF'
#!/bin/bash
false &&
	set -euo pipefail
true || set -euo pipefail
: | set -euo pipefail
EOF
	cat >"${tmp}/continued-heredoc" <<'EOF'
#!/bin/bash
set -euo pipefail
cat <<DOC
DO\
C
set +u
EOF
	cat >"${tmp}/quoted-continuation" <<'EOF'
#!/bin/bash
set -euo pipefail
cat <<'DOC'
DO\
C
set +u
DOC
EOF
	cat >"${tmp}/pipeline-options" <<'EOF'
#!/bin/bash
set -euo pipefail
set +u | cat
: | set +o pipefail
set +e &
EOF
	local disable
	for disable in '+e' '+u' '+o pipefail'; do
		printf '#!/bin/bash\nset -euo pipefail; : && set %s\n' "$disable" >"${tmp}/cleared-inline"
		if file_is_strict "${tmp}/cleared-inline"; then fail "inline set $disable was ignored"; else pass "inline set $disable"; fi
	done
	if file_is_strict "${tmp}/terminator"; then pass "command terminator"; else fail "command terminator"; fi
	if file_is_strict "${tmp}/operands"; then pass "stop at operands"; else fail "operands parsed as options"; fi
	if file_is_strict "${tmp}/invalid-option"; then fail "invalid option name accepted"; else pass "invalid option name rejected"; fi
	if file_is_strict "${tmp}/heredocs"; then pass "heredoc bodies ignored"; else fail "heredoc body affects options"; fi
	if file_is_strict "${tmp}/heredoc-only"; then fail "heredoc body enables strict mode"; else pass "heredoc body cannot enable strict mode"; fi
	if file_is_strict "${tmp}/after-heredoc"; then fail "set after heredoc ignored"; else pass "set after heredoc"; fi

	if file_is_strict "${tmp}/subshell"; then fail "subshell set enabled strict mode"; else pass "subshell set ignored"; fi
	if file_is_strict "${tmp}/arithmetic"; then pass "shift is not a heredoc"; else fail "shift treated as heredoc"; fi

	if file_is_strict "${tmp}/redirection"; then pass "redirections are not operands"; else fail "redirection hid set options"; fi
	if file_is_strict "${tmp}/literal-delimiter"; then fail "literal heredoc delimiter not recognized"; else pass "literal heredoc delimiter recognized"; fi
	if file_is_strict "${tmp}/conditional"; then fail "conditional set enabled strict mode"; else pass "conditional set cannot establish strict mode"; fi

	if file_is_strict "${tmp}/continued-heredoc"; then fail "continued delimiter was missed"; else pass "unquoted heredoc continuation"; fi
	if file_is_strict "${tmp}/quoted-continuation"; then pass "quoted heredoc stays literal"; else fail "quoted heredoc lines were joined"; fi
	if file_is_strict "${tmp}/pipeline-options"; then pass "subshell option changes stay local"; else fail "subshell set cleared parent flags"; fi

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
