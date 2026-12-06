#!/bin/bash
# Tests for gitnexus_clone_repair.sh (self-healing for GitNexus auto-sync clones).
# Uses throwaway local git repositories only: no network, no SSH, no real clones.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPAIR="$REPO_ROOT/maintenance/bin/gitnexus_clone_repair.sh"

test_failed=0
tmp_root="$(mktemp -d)"
trap 'rm -rf "$tmp_root"' EXIT
# Isolate fixture Git from workstation signing, hooks, templates, and SSH.
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_ALLOW_PROTOCOL=file
export GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND=/usr/bin/false
unset SSH_AUTH_SOCK GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_CONFIG_PARAMETERS
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=commit.gpgSign GIT_CONFIG_VALUE_0=false

# The user's global core.hooksPath may install a pre-commit gate (for example a
# LiveReview attestation check) that rejects commits in throwaway fixtures.
# Every fixture repo below points at an empty hooks directory instead, so the
# tests never run, satisfy, or depend on any real hook.
empty_hooks="$tmp_root/empty-hooks"
mkdir -p "$empty_hooks"

# Initialise a throwaway repository with hooks disabled. $1 = path
init_repo() {
	git init -q -b "${2:-main}" "$1"
	git -C "$1" config core.hooksPath "$empty_hooks"
	git -C "$1" config user.email t@example.com
	git -C "$1" config user.name t
}

# Build a throwaway clone of a local "remote" that tracks .gitnexusrc.
# $1 = name, $2 = remote branch (main or master)
make_clone() {
	local name="$1" branch="${2:-main}"
	local remote="$tmp_root/$name-remote" seed="$tmp_root/$name-seed" clone="$tmp_root/$name"
	# A bare remote needs a commit before it can be cloned, so seed it first.
	init_repo "$seed" "$branch"
	echo '{"embeddings": true}' >"$seed/.gitnexusrc"
	git -C "$seed" add .gitnexusrc
	git -C "$seed" commit -q -m "add gitnexusrc"
	git clone -q --bare "$seed" "$remote"
	git clone -q --branch "$branch" "$remote" "$clone"
	git -C "$clone" config core.hooksPath "$empty_hooks"
	git -C "$clone" config user.email t@example.com
	git -C "$clone" config user.name t
	# Leave the clone at the tracked file, then strand an untracked copy.
	rm "$clone/.gitnexusrc"
	echo '{"embeddings": true, "stranded": true}' >"$clone/.gitnexusrc"
	git -C "$clone" rm -q --cached .gitnexusrc
	git -C "$clone" commit -q -m "untrack gitnexusrc locally"
}

check() {
	# $1 = label, $2 = expected, $3 = actual
	if [[ $2 == "$3" ]]; then
		echo "Pass: $1"
	else
		echo "Fail: $1 (expected $2, got $3)"
		test_failed=1
	fi
}

verdict() {
	"$REPAIR" "$1" | sed -n 's/^repair: [^-]*=//p'
}

test_clean_clone() {
	local d="$tmp_root/clean"
	init_repo "$d"
	check "clean clone" clean "$(verdict "$d")"
}

test_not_a_clone() {
	mkdir -p "$tmp_root/notclone"
	check "not a clone" not-a-clone "$(verdict "$tmp_root/notclone")"
}

test_stranded_gitnexusrc_is_moved_aside() {
	make_clone stranded
	local d="$tmp_root/stranded"
	mkdir "$d/.claude"
	printf '/.claude/\n' >>"$d/.git/info/exclude"
	printf 'keep' >"$d/.claude/private"
	check "stranded .gitnexusrc moved" moved-stranded-gitnexusrc "$(verdict "$d")"
	check "ignored user file survives collision repair" keep "$(cat "$d/.claude/private")"
	local backups
	shopt -s nullglob
	backups=("$d"/.git/stranded/repair.*/.gitnexusrc)
	shopt -u nullglob
	check "exactly one backup" 1 "${#backups[@]}"
	if [[ -f ${backups[0]:-} ]]; then
		check "backup bytes match stranded file" yes "$(printf '%s\n' '{"embeddings": true, "stranded": true}' | cmp -s - "${backups[0]}" && echo yes || echo no)"
	fi
	check "checkout no longer blocked" 0 "$(git -C "$d" checkout --no-overwrite-ignore -B main origin/main >/dev/null 2>&1; echo $?)"
}

test_stranded_gitnexusrc_on_master_branch() {
	make_clone masterrepo master
	local d="$tmp_root/masterrepo"
	check "master-branch .gitnexusrc moved" moved-stranded-gitnexusrc "$(verdict "$d")"
}

test_tracked_modified_gitnexusrc_is_kept() {
	local d="$tmp_root/trackedmod"
	init_repo "$d"
	echo '{"embeddings": true}' >"$d/.gitnexusrc"
	git -C "$d" add .gitnexusrc
	git -C "$d" commit -q -m init
	echo '{"embeddings": false}' >"$d/.gitnexusrc"
	check "tracked modified kept" gitnexusrc-modified "$(verdict "$d")"
	check "tracked modification preserved" '{"embeddings": false}' "$(cat "$d/.gitnexusrc")"
}

test_untracked_file_is_left_alone() {
	local d="$tmp_root/untracked"
	init_repo "$d"
	echo "notes" >"$d/notes.txt"
	check "untracked file left alone" untracked-files-present "$(verdict "$d")"
}

test_ignored_user_files_are_preserved() {
	local d="$tmp_root/overlay"
	init_repo "$d"
	echo base >"$d/AGENTS.md"
	git -C "$d" add AGENTS.md
	git -C "$d" commit -q -m init
	echo "generated" >"$d/AGENTS.md"
	printf '/.claude/\n' >>"$d/.git/info/exclude"
	mkdir "$d/.claude"
	printf 'user-only\n' >"$d/.claude/local.md"
	git -C "$d" check-ignore -q -- .claude/local.md
	check "no collision, no repair" untracked-files-present "$(verdict "$d")"
	check "tracked edits preserved" generated "$(cat "$d/AGENTS.md")"
	check "ignored user file survives" user-only "$(cat "$d/.claude/local.md")"
}

test_overlay_plus_real_change_is_not_touched() {
	local d="$tmp_root/mixed"
	init_repo "$d"
	echo base >"$d/AGENTS.md"
	git -C "$d" add AGENTS.md
	git -C "$d" commit -q -m init
	echo generated >"$d/AGENTS.md"
	echo mine >"$d/real.txt"
	check "mixed dirt not touched" untracked-files-present "$(verdict "$d")"
	check "mixed real change kept" generated "$(cat "$d/AGENTS.md")"
}

test_no_args_exits_64() {
	local rc=0
	"$REPAIR" >/dev/null 2>&1 || rc=$?
	check "no args exit code" 64 "$rc"
}

test_no_args_exits_64
test_clean_clone
test_not_a_clone
test_stranded_gitnexusrc_is_moved_aside
test_stranded_gitnexusrc_on_master_branch
test_tracked_modified_gitnexusrc_is_kept
test_untracked_file_is_left_alone
test_ignored_user_files_are_preserved
test_overlay_plus_real_change_is_not_touched

if [[ $test_failed -eq 0 ]]; then
	echo "All gitnexus_clone_repair tests passed."
else
	echo "gitnexus_clone_repair tests FAILED."
fi
exit "$test_failed"
