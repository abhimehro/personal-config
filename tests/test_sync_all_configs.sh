#!/usr/bin/env bash
# Exercise the real sync and verification scripts with disposable paths.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
test_dir="$(mktemp -d)"
trap 'find "$test_dir" -depth -delete' EXIT
export REPO_ROOT="$test_dir/repo"
export HOME="$test_dir/home with spaces"
mock_bin="$test_dir/bin"
out="$test_dir/output"
sync="$repo_root/scripts/sync_all_configs.sh"
verify="$repo_root/scripts/verify_all_configs.sh"
starship="$REPO_ROOT/configs/.config/starship.toml"
fish_dir="$REPO_ROOT/configs/.config/fish"
fish_link="$HOME/.config/fish"

mkdir -p "$HOME" "$mock_bin" "$fish_dir" "$REPO_ROOT"/{.cursor,.vscode,configs/ssh}
touch "$REPO_ROOT/configs/ssh/"{config,agent.toml}
printf 'palette = "dracula"\n' >"$starship"
touch "$REPO_ROOT/configs/.gitconfig" "$REPO_ROOT/.gitmessage"

expect_failure() {
	local expected_message="$1"
	shift
	if "$@" >"$out" 2>&1 || ! grep -Fq "$expected_message" "$out"; then
		cat "$out" >&2
		printf 'Expected sync/verify failure: %s\n' "$expected_message" >&2
		exit 1
	fi
}

"$sync" --dry-run >"$out"
grep -Fq 'Would create symlink' "$out"
[[ ! -e $HOME/.ssh && ! -e $HOME/.config ]]

# Back up ordinary files and directories, replace owned wrong links (including
# dangling ones), and leave correct links alone on a subsequent sync.
mkdir -p "$HOME/.ssh" "$fish_link"
printf 'existing SSH config\n' >"$HOME/.ssh/config"
printf 'existing Fish config\n' >"$fish_link/old.conf"
ln -s "$test_dir/nonexistent" "$HOME/.cursor"
"$sync" >"$out"
"$sync" >"$out"
grep -Fq "$fish_link symlink is intact" "$out"
grep -Fxq 'existing SSH config' "$HOME/.ssh"/config.backup.*
grep -Fxq 'existing Fish config' "$HOME/.config"/fish.backup.*/old.conf
"$verify"

# Report failures from separate sections in one pass without inspecting a
# Fish config reached through a link that did not pass verification.
unlink "$HOME/.ssh/config"
unlink "$fish_link"
mkdir "$test_dir/unverified-fish"
printf 'set NM_ROOT unexpected\n' >"$test_dir/unverified-fish/config.fish"
ln -s "$test_dir/unverified-fish" "$fish_link"
expect_failure 'To fix issues, run: ./scripts/sync_all_configs.sh' "$verify"
grep -Fq '2 configuration symlink check(s) failed.' "$out"
grep -Fq "Expected a symlink: $HOME/.ssh/config" "$out"
grep -Fq "Symlink does not point to $fish_dir: $fish_link" "$out"
if grep -Fq 'NM_ROOT environment variable found' "$out"; then
	echo 'Verified Fish content through a rejected link' >&2
	exit 1
fi
unlink "$fish_link"
ln -s "$fish_dir" "$fish_link"
ln -s "$REPO_ROOT/configs/ssh/config" "$HOME/.ssh/config"

# stat reports ownership of the symlink inode, not of its readable target.
# Use deterministic fake metadata so the test need not run chown as root.
export REAL_STAT FOREIGN_UID OWNER_TEST_LINK
REAL_STAT="$(command -v stat)"
FOREIGN_UID=$((EUID + 1))
cat >"$mock_bin/stat" <<'STUB'
#!/usr/bin/env bash
for arg; do last="$arg"; done
if [[ $last == "$OWNER_TEST_LINK" && (-z ${OWNER_TEST_MARKER:-} || -e $OWNER_TEST_MARKER) ]]; then
	printf '%s:1:1\n' "$FOREIGN_UID"
else
	exec "$REAL_STAT" "$@"
fi
STUB
chmod +x "$mock_bin/stat"
for OWNER_TEST_LINK in "$HOME/.ssh/config" "$fish_link"; do
	expected="$(readlink "$OWNER_TEST_LINK")"
	expect_failure 'Cannot verify symlink ownership' env PATH="$mock_bin:$PATH" "$sync"
	expect_failure 'Cannot verify symlink ownership' env PATH="$mock_bin:$PATH" "$verify"
	[[ $(readlink "$OWNER_TEST_LINK") == "$expected" ]]
done
OWNER_TEST_LINK=''

# Required targets cannot be skipped, even when the link already matches.
mv "$starship" "$test_dir/starship"
expect_failure 'Expected a readable file target' "$sync"
expect_failure 'Expected a readable file target' "$verify"
mv "$test_dir/starship" "$starship"
mv "$fish_dir" "$test_dir/fish"
expect_failure 'Expected a readable directory target' "$sync" --dry-run
mv "$test_dir/fish" "$fish_dir"
if ((EUID != 0)); then
	chmod 000 "$starship"
	expect_failure 'Expected a readable file target' "$sync"
	chmod 600 "$starship"
	chmod 600 "$fish_dir"
	expect_failure 'Expected a readable directory target' "$sync"
	chmod 700 "$fish_dir"
fi

# Simulate a change at the destination after the creation call reports success.
# Also verify that a directory appearing at the destination is never populated.
export REAL_PERL RACE_LINK RACE_MODE
REAL_PERL="$(command -v perl)"
RACE_LINK="$HOME/.config/starship.toml"
cat >"$mock_bin/perl" <<'STUB'
#!/usr/bin/env bash
action="${@: -4:1}"
dest="${@: -3:1}"
target="${@: -2:1}"
if [[ $action == create && $dest == "$RACE_LINK" ]]; then
	case "$RACE_MODE" in
	wrong)
		ln -s '/dev/null' "$dest"
		exit 0
		;;
	directory) mkdir "$dest" ;;
	failed) exit 127 ;;
	occupied) printf 'new config\n' >"$dest" ;;
	vanished)
		"$REAL_PERL" "$@" || exit $?
		mv "$target" "$target.moved"
		exit
		;;
	replaced)
		"$REAL_PERL" "$@" || exit $?
		# The new link has the same owner and target, but a different inode.
		ln -s "$target" "$dest.competing"
		mv "$dest.competing" "$dest"
		exit
		;;
	esac
fi
exec "$REAL_PERL" "$@"
STUB
chmod +x "$mock_bin/perl"
unlink "$RACE_LINK"
RACE_MODE=wrong
expect_failure 'Symlink does not point to' env PATH="$mock_bin:$PATH" "$sync"
[[ $(readlink "$RACE_LINK") == /dev/null ]]
unlink "$RACE_LINK"
RACE_MODE=directory
expect_failure 'Cannot create config symlink' env PATH="$mock_bin:$PATH" "$sync"
[[ -d $RACE_LINK && -z $(find "$RACE_LINK" -mindepth 1 -print) ]]

# The standalone SSH and Zsh entrypoints use the same ownership checks.
mkdir -p "$REPO_ROOT/scripts/lib"
cp "$repo_root/scripts/sync_ssh_config.sh" "$REPO_ROOT/scripts/"
cp "$repo_root/scripts/lib/config-links.sh" "$REPO_ROOT/scripts/lib/"
ssh_sync="$REPO_ROOT/scripts/sync_ssh_config.sh"
"$ssh_sync" >"$out"

# An existing file or symlink is restored on failure. If another writer
# occupies the name first, keep the new entry and leave the backup recoverable.
RACE_LINK="$HOME/.ssh/config"
unlink "$RACE_LINK"
printf 'original config\n' >"$RACE_LINK"
RACE_MODE=failed
expect_failure 'Restored original config' env PATH="$mock_bin:$PATH" "$ssh_sync"
[[ ! -L $RACE_LINK ]]
grep -Fxq 'original config' "$RACE_LINK"
RACE_MODE=vanished
expect_failure 'Expected a readable file target' env PATH="$mock_bin:$PATH" "$ssh_sync"
grep -Fq 'Restored original config' "$out"
[[ ! -L $RACE_LINK ]]
grep -Fxq 'original config' "$RACE_LINK"
mv "$REPO_ROOT/configs/ssh/config.moved" "$REPO_ROOT/configs/ssh/config"
RACE_MODE=occupied
expect_failure 'original saved at' env PATH="$mock_bin:$PATH" "$ssh_sync"
grep -Fxq 'new config' "$RACE_LINK"
grep -Fxq 'original config' "$HOME/.ssh"/config.broken.*
unlink "$RACE_LINK"
ln -s "$REPO_ROOT/configs/ssh/config" "$RACE_LINK"
unlink "$HOME/.ssh/agent.toml"
ln -s 'prior-agent.toml' "$HOME/.ssh/agent.toml"
RACE_LINK="$HOME/.ssh/agent.toml"
RACE_MODE=failed
expect_failure 'Restored original config' env PATH="$mock_bin:$PATH" "$ssh_sync"
[[ $(readlink "$RACE_LINK") == prior-agent.toml ]]
RACE_MODE=replaced
expect_failure 'Symlink changed after creation' env PATH="$mock_bin:$PATH" "$ssh_sync"
grep -Fq 'original saved at' "$out"
[[ $(readlink "$RACE_LINK") == "$REPO_ROOT/configs/ssh/agent.toml" ]]
[[ $(readlink "$HOME/.ssh"/agent.toml.broken.*) == prior-agent.toml ]]

OWNER_TEST_LINK="$HOME/.ssh/config"
expect_failure 'Cannot verify symlink ownership' env PATH="$mock_bin:$PATH" "$ssh_sync"
mv "$REPO_ROOT/configs/ssh/config" "$test_dir/ssh-config"
expect_failure 'Expected a readable file target' "$ssh_sync"

zsh_sync="$repo_root/scripts/sync_zsh_config.sh"
printf 'export EDITOR=vi\n' >"$HOME/.zshrc"
RACE_LINK="$HOME/.zshrc"
RACE_MODE=failed
expect_failure 'Restored original config' env PATH="$mock_bin:$PATH" "$zsh_sync"
[[ ! -L $HOME/.zshrc ]]
grep -Fxq 'export EDITOR=vi' "$HOME/.zshrc"
"$zsh_sync" >"$out"
[[ $(readlink "$HOME/.zshrc") == "$REPO_ROOT/configs/.zshrc" ]]
OWNER_TEST_LINK="$HOME/.zshrc"
expect_failure 'Cannot verify symlink ownership' env PATH="$mock_bin:$PATH" "$zsh_sync"
mv "$REPO_ROOT/configs/.zshrc" "$test_dir/zshrc"
expect_failure 'Local .zshrc is missing or unreadable' "$zsh_sync"

# Swap the source link before cp reads it. Neither import mode may publish
# the replacement, and target changes and ownership errors remain distinct.
export REAL_CP OWNER_TEST_MARKER CHANGED_ZSH_TARGET ZSH_SWAP_BACK ZSH_BACKUP_APPEND
REAL_CP="$(command -v cp)"
OWNER_TEST_MARKER="$test_dir/zsh-link-replaced"
CHANGED_ZSH_TARGET="$test_dir/other-zshrc"
ZSH_SWAP_BACK=0
ZSH_BACKUP_APPEND=0
printf 'export EDITOR=nano\n' >"$CHANGED_ZSH_TARGET"
printf 'export EDITOR=ed\n' >"$test_dir/repo-zshrc-before"
cp "$test_dir/repo-zshrc-before" "$REPO_ROOT/configs/.zshrc"
cat >"$mock_bin/cp" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
if [[ $ZSH_BACKUP_APPEND == 1 ]]; then
	"$REAL_CP" "$@"
	if [[ $1 == "$REPO_ROOT/configs/.zshrc" && $2 == "$REPO_ROOT/configs/.zshrc.backup."* ]]; then
		printf 'export NEW_EDIT=yes\n' >>"$HOME/.zshrc"
	fi
	exit
fi
if [[ $1 == -L && $2 == "$HOME/.zshrc" ]]; then
	if [[ $ZSH_SWAP_BACK == 1 ]]; then
		mv "$2" "$2.saved-test"
	else
		unlink "$2"
	fi
	ln -s "$CHANGED_ZSH_TARGET" "$2"
	touch "$OWNER_TEST_MARKER"
	"$REAL_CP" "$@"
	if [[ $ZSH_SWAP_BACK == 1 ]]; then
		unlink "$2"
		mv "$2.saved-test" "$2"
	fi
	exit
fi
exec "$REAL_CP" "$@"
STUB
chmod +x "$mock_bin/cp"

check_zsh_import_rejected() {
	local expected_message="$1"
	shift
	unlink "$HOME/.zshrc"
	ln -s "$test_dir/zshrc" "$HOME/.zshrc"
	if [[ -e $OWNER_TEST_MARKER ]]; then
		unlink "$OWNER_TEST_MARKER"
	fi
	expect_failure "$expected_message" env PATH="$mock_bin:$PATH" "$zsh_sync" "$@"
	if [[ -n $OWNER_TEST_LINK ]] && grep -Fq 'Local .zshrc symlink changed during sync' "$out"; then
		echo 'Zsh sync misreported an ownership failure as a target change' >&2
		exit 1
	fi
	if ! cmp -s "$test_dir/repo-zshrc-before" "$REPO_ROOT/configs/.zshrc"; then
		echo 'Zsh sync published the swapped source before verification' >&2
		exit 1
	fi
	if [[ $ZSH_SWAP_BACK == 1 ]]; then
		[[ $(readlink "$HOME/.zshrc") == "$test_dir/zshrc" ]]
	else
		[[ $(readlink "$HOME/.zshrc") == "$CHANGED_ZSH_TARGET" ]]
	fi
	[[ -z $(find "$REPO_ROOT/configs" -maxdepth 1 -name '.zshrc.stage.*' -print) ]]
}

OWNER_TEST_LINK=''
check_zsh_import_rejected 'Local .zshrc symlink changed during sync'
check_zsh_import_rejected 'Local .zshrc symlink changed during sync' --no-symlink
OWNER_TEST_LINK="$HOME/.zshrc"
check_zsh_import_rejected 'Cannot verify symlink ownership'
check_zsh_import_rejected 'Cannot verify symlink ownership' --no-symlink

"$zsh_sync" --no-symlink >"$out"
cmp "$CHANGED_ZSH_TARGET" "$REPO_ROOT/configs/.zshrc"
[[ $(readlink "$HOME/.zshrc") == "$CHANGED_ZSH_TARGET" ]]

# Even if the original symlink inode and target are put back before the
# recheck, the staged bytes from the transient target must not be published.
cp "$test_dir/repo-zshrc-before" "$REPO_ROOT/configs/.zshrc"
OWNER_TEST_LINK=''
ZSH_SWAP_BACK=1
check_zsh_import_rejected 'Local .zshrc contents changed during sync'
check_zsh_import_rejected 'Local .zshrc contents changed during sync' --no-symlink

# In-place edits during backup do not change the source inode. Both import
# modes must reject stale staged bytes and leave the edited local file active.
unlink "$HOME/.zshrc"
ZSH_BACKUP_APPEND=1
RACE_LINK=''
check_zsh_backup_edit_rejected() {
	printf 'export EDITOR=vi\n' >"$HOME/.zshrc"
	cp "$test_dir/repo-zshrc-before" "$REPO_ROOT/configs/.zshrc"
	expect_failure 'Local .zshrc contents changed during sync' env PATH="$mock_bin:$PATH" "$zsh_sync" "$@"
	cmp "$test_dir/repo-zshrc-before" "$REPO_ROOT/configs/.zshrc"
	[[ ! -L $HOME/.zshrc ]]
	grep -Fxq 'export NEW_EDIT=yes' "$HOME/.zshrc"
}
check_zsh_backup_edit_rejected
check_zsh_backup_edit_rejected --no-symlink

# An edit after publication must also prevent replacing the local file.
publish_bin="$test_dir/publish-bin"
mkdir "$publish_bin"
export REAL_MV
REAL_MV="$(command -v mv)"
cat >"$publish_bin/mv" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
"$REAL_MV" "$@"
if [[ $1 == -f && $2 == "$REPO_ROOT/configs/.zshrc.stage."* && $3 == "$REPO_ROOT/configs/.zshrc" ]]; then
	printf 'export NEW_EDIT=yes\n' >>"$HOME/.zshrc"
fi
STUB
chmod +x "$publish_bin/mv"
printf 'export EDITOR=vi\n' >"$HOME/.zshrc"
expect_failure 'Local .zshrc contents changed during sync' env PATH="$publish_bin:$PATH" "$zsh_sync"
[[ ! -L $HOME/.zshrc ]]
grep -Fxq 'export NEW_EDIT=yes' "$HOME/.zshrc"
grep -Fxq 'export EDITOR=vi' "$REPO_ROOT/configs/.zshrc"

# A save after the last pre-relink check must also be detected on the moved
# original, so the newly edited file is restored before a symlink is installed.
relink_bin="$test_dir/relink-bin"
mkdir "$relink_bin"
cat >"$relink_bin/mv" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
if [[ ($1 == -nT || $1 == -nh) && $2 == "$HOME/.zshrc" && $3 == "$HOME/.zshrc.backup."* ]]; then
	printf 'export NEW_EDIT=yes\n' >>"$2"
fi
exec "$REAL_MV" "$@"
STUB
chmod +x "$relink_bin/mv"
relink_home="$test_dir/relink-home"
relink_repo="$test_dir/relink-repo"
mkdir -p "$relink_home" "$relink_repo/configs"
printf 'export EDITOR=vi\n' >"$relink_home/.zshrc"
printf 'export EDITOR=ed\n' >"$relink_repo/configs/.zshrc"
expect_failure 'Local .zshrc contents changed during sync' env HOME="$relink_home" REPO_ROOT="$relink_repo" PATH="$relink_bin:$PATH" "$zsh_sync"
[[ ! -L $relink_home/.zshrc ]]
grep -Fxq 'export NEW_EDIT=yes' "$relink_home/.zshrc"
grep -Fxq 'export EDITOR=vi' "$relink_repo/configs/.zshrc"

# BSD mv can move a source into a directory that appeared since the check.
# Simulate that specific Darwin behavior and require an accurate recovery path.
darwin_bin="$test_dir/darwin-bin"
mkdir "$darwin_bin"
cat >"$darwin_bin/uname" <<'STUB'
#!/usr/bin/env bash
echo Darwin
STUB
cat >"$darwin_bin/mv" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
[[ $1 == -nh ]]
mkdir "$3"
exec "$REAL_MV" "$2" "$3"
STUB
chmod +x "$darwin_bin/uname" "$darwin_bin/mv"
original="$test_dir/darwin-original"
collision="$test_dir/darwin-collision"
printf 'original config\n' >"$original"
# shellcheck disable=SC2016 # Expanded by the child Bash, not this test.
expect_failure "original saved at $collision/${original##*/}" env PATH="$darwin_bin:$PATH" bash -c '
	source "$1"
	config_move_to_free_path "$2" "$3"
' _ "$repo_root/scripts/lib/config-links.sh" "$original" "$collision"
[[ ! -e $original ]]
grep -Fxq 'original config' "$collision/${original##*/}"

# Two imports in the same second must create distinct backups, without
# touching even a pre-existing symlink at the old timestamp-only name.
date_bin="$test_dir/date-bin"
mkdir "$date_bin"
export REAL_DATE FIXED_DATE
REAL_DATE="$(command -v date)"
FIXED_DATE=20000101_010101
cat >"$date_bin/date" <<'STUB'
#!/usr/bin/env bash
if [[ ${1:-} == '+%Y%m%d_%H%M%S' ]]; then
	printf '%s\n' "$FIXED_DATE"
else
	exec "$REAL_DATE" "$@"
fi
STUB
chmod +x "$date_bin/date"
old_backup="$REPO_ROOT/configs/.zshrc.backup.$FIXED_DATE"
printf 'keep unchanged\n' >"$test_dir/backup-decoy"
ln -s "$test_dir/backup-decoy" "$old_backup"
printf 'export EDITOR=original\n' >"$REPO_ROOT/configs/.zshrc"
printf 'export EDITOR=first\n' >"$HOME/.zshrc"
PATH="$date_bin:$PATH" "$zsh_sync" --no-symlink >"$out"
printf 'export EDITOR=second\n' >"$HOME/.zshrc"
PATH="$date_bin:$PATH" "$zsh_sync" --no-symlink >"$out"
backup_files=("$old_backup".*)
[[ ${#backup_files[@]} == 2 ]]
grep -Fxq 'export EDITOR=original' "${backup_files[@]}"
grep -Fxq 'export EDITOR=first' "${backup_files[@]}"
[[ $(readlink "$old_backup") == "$test_dir/backup-decoy" ]]
grep -Fxq 'keep unchanged' "$test_dir/backup-decoy"
cmp "$HOME/.zshrc" "$REPO_ROOT/configs/.zshrc"

# A locally owned symlink is not sufficient if its referent belongs to
# another user. Test ownership independently for the leaf and resolved stat.
resolved_bin="$test_dir/resolved-bin"
mkdir "$resolved_bin"
export RESOLVED_OWNER_MARKER
RESOLVED_OWNER_MARKER=''
cat >"$resolved_bin/stat" <<'STUB'
#!/usr/bin/env bash
if [[ ($1 == -Lc || $1 == -Lf) && ${!#} == "$HOME/.zshrc" &&
	(-z $RESOLVED_OWNER_MARKER || -e $RESOLVED_OWNER_MARKER) ]]; then
	actual=$("$REAL_STAT" "$@") || exit 1
	printf '%s:%s\n' "$FOREIGN_UID" "${actual#*:}"
else
	exec "$REAL_STAT" "$@"
fi
STUB
cat >"$resolved_bin/cp" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
"$REAL_CP" "$@"
if [[ -n $RESOLVED_OWNER_MARKER && $1 == -L && $2 == "$HOME/.zshrc" ]]; then
	touch "$RESOLVED_OWNER_MARKER"
fi
STUB
chmod +x "$resolved_bin/stat" "$resolved_bin/cp"
unlink "$HOME/.zshrc"
ln -s "$CHANGED_ZSH_TARGET" "$HOME/.zshrc"
cp "$test_dir/repo-zshrc-before" "$REPO_ROOT/configs/.zshrc"
backups_before=$(find "$REPO_ROOT/configs" -maxdepth 1 -name '.zshrc.backup.*' -print | sort)
check_foreign_zsh_source() {
	expect_failure 'Cannot verify resolved .zshrc ownership' env PATH="$resolved_bin:$PATH" "$zsh_sync" "$@"
	cmp "$test_dir/repo-zshrc-before" "$REPO_ROOT/configs/.zshrc"
	[[ $(readlink "$HOME/.zshrc") == "$CHANGED_ZSH_TARGET" ]]
	[[ $(find "$REPO_ROOT/configs" -maxdepth 1 -name '.zshrc.backup.*' -print | sort) == "$backups_before" ]]
	[[ -z $(find "$REPO_ROOT/configs" -maxdepth 1 -name '.zshrc.stage.*' -print) ]]
}
check_foreign_zsh_source
check_foreign_zsh_source --no-symlink

# Also simulate ownership changing only after the staging copy finishes.
RESOLVED_OWNER_MARKER="$test_dir/referent-owner-changed"
check_foreign_zsh_source
[[ -e $RESOLVED_OWNER_MARKER ]]
unlink "$RESOLVED_OWNER_MARKER"
check_foreign_zsh_source --no-symlink
[[ -e $RESOLVED_OWNER_MARKER ]]

# A relative alias to the repository file must never copy over that file.
# Only default sync should replace the relative link with the canonical path.
HOME="$test_dir/alias-home"
REPO_ROOT="$HOME/dev/personal-config"
mkdir -p "$REPO_ROOT/configs"
printf 'export EDITOR=relative\n' >"$REPO_ROOT/configs/.zshrc"
relative_target='dev/personal-config/configs/.zshrc'
ln -s "$relative_target" "$HOME/.zshrc"
repo_inode=$(stat -c '%d:%i' "$REPO_ROOT/configs/.zshrc" 2>/dev/null || stat -f '%d:%i' "$REPO_ROOT/configs/.zshrc")
for option in --no-symlink --extract-only; do
	"$zsh_sync" "$option" >"$out"
	[[ $(readlink "$HOME/.zshrc") == "$relative_target" ]]
done
"$zsh_sync" >"$out"
[[ $(readlink "$HOME/.zshrc") == "$REPO_ROOT/configs/.zshrc" ]]
"$zsh_sync" >"$out"
[[ $(stat -c '%d:%i' "$REPO_ROOT/configs/.zshrc" 2>/dev/null || stat -f '%d:%i' "$REPO_ROOT/configs/.zshrc") == "$repo_inode" ]]
[[ -z $(find "$REPO_ROOT/configs" -maxdepth 1 \( -name '.zshrc.backup.*' -o -name '.zshrc.stage.*' \) -print) ]]
grep -Fxq 'export EDITOR=relative' "$REPO_ROOT/configs/.zshrc"

echo 'Config sync regression tests passed.'
