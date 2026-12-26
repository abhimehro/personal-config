#!/usr/bin/env bash
# Regression fixtures for PR #2899. Do not query or delete host data.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_DIR=$(mktemp -d 2>/dev/null || mktemp -d -t test-maintenance-review)
cleanup() {
	chmod u+w "$TEST_DIR/locked" 2>/dev/null || true
	rm -rf -- "$TEST_DIR"
}
trap cleanup EXIT
fail() {
	printf 'FAIL: %s\n' "$*" >&2
	exit 1
}

# Test the real find permission failure and the streamed consumer's aggregate
# status. Root bypasses directory write protection, so use a non-root worker.
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$REPO_ROOT/maintenance/lib/destructive_ops.sh"
if ((EUID != 0)); then
	mkdir "$TEST_DIR/locked" "$TEST_DIR/writable"
	locked="$TEST_DIR/locked/"$'old\nlog'
	writable="$TEST_DIR/writable/old log"
	touch "$locked" "$writable"
	chmod 500 "$TEST_DIR/locked"
	DRY_RUN=0 destructive_find_delete "$TEST_DIR/locked" -type f >"$TEST_DIR/find.count" 2>"$TEST_DIR/find.audit"
	printf -v expected '[DELETE] Failed to remove: %q' "$locked"
	grep -Fxq -- "$expected" "$TEST_DIR/find.audit" || fail 'find did not audit the failed path'
	[[ ! -s $TEST_DIR/find.count && -f $locked ]] || fail 'find counted a failed deletion'
	rc=0
	printf '%s\0' "$locked" "$writable" | DRY_RUN=0 destructive_remove_paths -f >"$TEST_DIR/stream.count" 2>"$TEST_DIR/stream.audit" || rc=$?
	grep -Fxq -- "$expected" "$TEST_DIR/stream.audit" || fail 'stream did not audit the failed path'
	[[ $rc -eq 1 && -f $locked && ! -e $writable && $(cat "$TEST_DIR/stream.count") == 1 ]] || fail 'stream did not retain failure while continuing'
else
	printf 'SKIP: directory permissions fixture requires a non-root effective UID\n'
fi

fixture="$TEST_DIR/maintenance"
mock="$TEST_DIR/mock"
export HOME="$TEST_DIR/home"
export TEST_CONFIG_TMP="$TEST_DIR/configured temp"
export TEST_PROJECTS="$TEST_DIR/projects"
mkdir -p "$fixture/"{bin,conf,lib} "$mock" "$HOME" "$TEST_CONFIG_TMP" "$TEST_PROJECTS"
cp "$REPO_ROOT/maintenance/bin/"{execute_cleanup,node_maintenance,brew_maintenance,system_cleanup}.sh "$fixture/bin/"
cp "$REPO_ROOT/maintenance/lib/"{common,config,destructive_ops,foreground_timeout}.sh "$fixture/lib/"
cat >"$fixture/conf/config.env" <<'CONFIG'
TMPDIR="$TEST_CONFIG_TMP"
DRY_RUN=0
REPO_SEARCH_PATHS="$TEST_PROJECTS"
NODE_MODULES_MAX_GB=5
NODE_MODULES_MAX_AGE_DAYS=90
CONFIG
chmod 600 "$fixture/conf/config.env"

# Stub commands that can mutate anything outside the fixture.
for command in sudo atsutil osascript terminal-notifier npm pip3 gem; do
	printf '#!/bin/sh\nexit 0\n' >"$mock/$command"
done
export CASK_FIXTURE="$TEST_DIR/caskroom"
export BREW_CALLS="$TEST_DIR/cleanup-brew.calls"
cat >"$mock/brew" <<'MOCK'
#!/bin/bash
printf '%s\n' "$*" >>"$BREW_CALLS"
if [[ $1 == --caskroom ]]; then
	printf '%s\n' "$CASK_FIXTURE"
fi
exit 0
MOCK
# Exercise the timed cleanup even on macOS hosts without GNU timeout.
cat >"$mock/timeout" <<'MOCK'
#!/bin/sh
[ "$2" = brew ] || exit 1
shift 2
exec "${0%/*}/brew" "$@"
MOCK
cat >"$mock/find" <<'MOCK'
#!/bin/bash
[[ $1 == /tmp ]] && exit 0
[[ $1 == "$CASK_FIXTURE/unreadable/.metadata" ]] && exit 1
# Simulate macOS find on GNU/Linux too.
for arg in "$@"; do
	[[ $arg == -quit ]] && exit 1
done
exec /usr/bin/find "$@"
MOCK
chmod +x "$mock/"*
export PATH="$mock:$PATH"
[[ $(command -v brew) == "$mock/brew" ]] || fail 'brew is not isolated to the fixture'

old_temp="$TEST_CONFIG_TMP/old-temp.fixture"
touch -t 202001010000 "$old_temp"
TMPDIR="$TEST_DIR" bash "$fixture/bin/execute_cleanup.sh" --dry-run >"$TEST_DIR/preview.log" 2>&1
grep -Fq 'Would run brew cleanup --prune=1' "$TEST_DIR/preview.log" || fail 'preview omitted Homebrew cleanup'
[[ ! -s $BREW_CALLS ]] || fail 'preview invoked Homebrew'
grep -Fq 'old-temp.fixture' "$TEST_DIR/preview.log" || fail 'preview did not use configured TMPDIR'
[[ -f $old_temp && ! -d $HOME/Library/Logs && ! -d $fixture/tmp ]] || fail 'preview wrote files'
TMPDIR="$TEST_DIR" bash "$fixture/bin/execute_cleanup.sh" --yes >"$TEST_DIR/live.log" 2>&1
[[ $(cat "$BREW_CALLS") == 'cleanup --prune=1' ]] || fail 'live cleanup did not invoke the expected brew command exactly once'
grep -Fq 'old-temp.fixture' "$HOME/Library/Logs/maintenance/execute_cleanup.log" || fail 'live did not use configured TMPDIR'
[[ ! -e $old_temp ]] || fail 'live fixture did not remove the same candidate'

# An unsuccessful scan with no output must not authorize deletion.
if destructive_tree_is_stale "$TEST_DIR/missing" 30 2>"$TEST_DIR/scan.audit"; then
	fail 'failed scan was mistaken for a stale tree'
fi
grep -Fq 'Incomplete scan under' "$TEST_DIR/scan.audit" || fail 'scan error was not audited'

# Both roots are old enough and large enough, but only one has no recent child.
for scenario in active stale; do
	project="$TEST_PROJECTS/$scenario"
	mkdir -p "$project/node_modules/dependency"
	touch "$project/package.json" "$project/node_modules/dependency/entry"
	touch -t 202001010000 "$project/node_modules" "$project/node_modules/dependency"
done
touch -t 202001010000 "$TEST_PROJECTS/stale/node_modules/dependency/entry"
cat >"$mock/du" <<'MOCK'
#!/bin/bash
printf '7340032\t%s\n' "$2"
MOCK
chmod +x "$mock/du"
bash "$fixture/bin/node_maintenance.sh" --dry-run >"$TEST_DIR/node.log" 2>&1
grep -Fq 'stale/node_modules' "$TEST_DIR/node.log" || fail 'stale node_modules missing from preview'
if grep -Fq 'active/node_modules' "$TEST_DIR/node.log"; then
	fail 'active node_modules selected despite recent nested activity'
fi
if grep -Fq 'Incomplete scan under' "$TEST_DIR/node.log"; then
	fail 'recent files were misreported as a failed scan'
fi

# Redirect the system-temp root to a fixture so a nested TMPDIR cannot make
# the test enumerate or delete files under the real /tmp.
system_temp="$TEST_DIR/system temp"
mkdir -p "$system_temp/nested"
export TEST_CONFIG_TMP="$system_temp/nested"
touch -t 202001010000 "$TEST_CONFIG_TMP/overlap.fixture"
sed "s|/tmp|$system_temp|g" "$fixture/bin/system_cleanup.sh" >"$fixture/bin/system_preview.sh"
derived="$HOME/Library/Developer/Xcode/DerivedData"
for scenario in active stale; do
	mkdir -p "$derived/$scenario/Build"
	touch "$derived/$scenario/Build/product"
	touch -t 202001010000 "$derived/$scenario" "$derived/$scenario/Build"
done
touch -t 202001010000 "$derived/stale/Build/product"
if ! bash "$fixture/bin/system_preview.sh" --dry-run >"$TEST_DIR/system.log" 2>&1; then
	cat "$TEST_DIR/system.log"
	fail 'system cleanup preview exited unsuccessfully'
fi
[[ $(grep -c 'Would remove: .*overlap.fixture' "$TEST_DIR/system.log") -eq 1 ]] || fail 'overlapping temp roots previewed the same file twice'
grep -Fq 'per-sweep matches' "$TEST_DIR/system.log" || fail 'preview did not identify remaining aggregate overlap'
grep -Eq 'Would remove: .*DerivedData/stale$' "$TEST_DIR/system.log" || fail 'stale DerivedData missing from preview'
if grep -Eq 'Would remove: .*DerivedData/active$' "$TEST_DIR/system.log"; then
	fail 'DerivedData with recent nested build output was selected'
fi

# Confirm Brew continues after its two audited Caskroom removal failures.
export BREW_CALLS="$TEST_DIR/brew.calls"
mkdir -p "$CASK_FIXTURE/has-metadata/.metadata/version/date/Casks" "$CASK_FIXTURE/has-metadata/old.upgrading" "$CASK_FIXTURE/leftover"
mkdir -p "$CASK_FIXTURE/unreadable/.metadata"
touch "$CASK_FIXTURE/has-metadata/.metadata/version/date/Casks/entry.json"
cat >"$mock/rm" <<'MOCK'
#!/bin/bash
for arg in "$@"; do
	if [[ $arg == "$CASK_FIXTURE/unreadable" ]]; then
		touch "$CASK_FIXTURE/removal-attempt"
	fi
	if [[ $arg == "$CASK_FIXTURE/"* ]]; then
		exit 1
	fi
done
exec /bin/rm "$@"
MOCK
chmod +x "$mock/rm"
bash "$fixture/bin/brew_maintenance.sh" >"$TEST_DIR/brew.log" 2>&1
grep -Fxq autoremove "$BREW_CALLS" || fail 'Caskroom failure stopped Homebrew autoremove'
grep -Fq 'Could not remove upgrade staging directory' "$TEST_DIR/brew.log" || fail 'upgrade staging failure not logged'
grep -Fq 'Could not remove Caskroom leftover' "$TEST_DIR/brew.log" || fail 'Caskroom failure not logged'
grep -Fq 'Could not scan Caskroom metadata for unreadable' "$TEST_DIR/brew.log" || fail 'metadata scan failure not logged'
[[ ! -e $CASK_FIXTURE/removal-attempt ]] || fail 'attempted removal after a failed Caskroom metadata scan'

printf '%s\n' 'PASS: escaped deletion failures, config parity, active dependency retention, and resilient Homebrew cleanup'
