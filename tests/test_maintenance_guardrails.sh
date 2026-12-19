#!/usr/bin/env bash
# Use only fixtures and mock launchd commands; never touch a host cache or service.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_DIR=$(mktemp -d 2>/dev/null || mktemp -d -t test-maintenance-guardrails)
trap 'rm -rf -- "$TEST_DIR"' EXIT
export HOME="$TEST_DIR/home with spaces"
mkdir -p "$HOME" "$TEST_DIR/maintenance/"{bin,conf,lib} "$TEST_DIR/mock"
cp "$REPO_ROOT/maintenance/bin/"{editor_cleanup,service_monitor,document_backup}.sh "$TEST_DIR/maintenance/bin/"
cp "$REPO_ROOT/maintenance/lib/"{common,config,destructive_ops,process_exclusions}.sh "$TEST_DIR/maintenance/lib/"
printf '#!/bin/sh\nexit 0\n' >"$TEST_DIR/mock/osascript"
chmod +x "$TEST_DIR/mock/osascript"
export PATH="$TEST_DIR/mock:$PATH"

fail() {
	printf 'FAIL: %s\n' "$*" >&2
	exit 1
}

config="$TEST_DIR/maintenance/conf/config.env"
export MARKER="$TEST_DIR/config-executed"
cat >"$config" <<'CONFIG'
: >"$MARKER"
DRY_RUN=0
CONFIG
chmod 600 "$config"
editor="$TEST_DIR/maintenance/bin/editor_cleanup.sh"

expect_refused() {
	if bash "$editor" --dry-run >"$TEST_DIR/editor.log" 2>&1; then
		fail "$1 config was not refused"
	fi
	grep -Fq 'refusing to ' "$TEST_DIR/editor.log" || fail "no security diagnostic for $1"
	[[ ! -e $MARKER ]] || fail "$1 config ran before validation"
}

chmod 622 "$config"
expect_refused 'group and world writable'
chmod 600 "$config"
chmod g+w "${config%/*}"
expect_refused 'writable parent'
chmod g-w "${config%/*}"
mv "$config" "$TEST_DIR/config-original"
ln -s "$TEST_DIR/config-original" "$config"
expect_refused 'symlinked'
mv "$TEST_DIR/config-original" "$config"

# An untrusted UID is rejected even on hosts where the test cannot use chown.
# shellcheck source=maintenance/lib/config.sh
source "$TEST_DIR/maintenance/lib/config.sh"
(
	stat() { printf '%d 600\n' "$((EUID + 1))"; }
	if _maintenance_trusted_mode "$config"; then
		fail 'unexpected owner accepted'
	fi
)

# A trusted config is sourced and cannot undo CLI preview.
mkdir -p "$HOME/Library/Application Support/Cursor/logs"
old_log="$HOME/Library/Application Support/Cursor/logs/"$'old\nname.log'
printf 'keep\n' >"$old_log"
touch -t 202001010000 "$old_log"
DRY_RUN=0 bash "$editor" --dry-run >"$TEST_DIR/editor.log" 2>&1
printf -v preview '[DELETE] Would remove: %q' "$old_log"
grep -Fxq -- "$preview" "$TEST_DIR/editor.log" || fail 'preview did not audit the exact escaped path'
[[ -f $MARKER && -f $old_log && ! -d $HOME/Library/Logs ]] || fail 'preview changed editor files/logs or did not load trusted config'

# Verify the same file is audited after a real deletion in the fixture only.
FORCE_RUN=1 bash "$editor" >"$TEST_DIR/editor.log" 2>&1
printf -v removed '[DELETE] Removed: %q' "$old_log"
grep -Fxq -- "$removed" "$HOME/Library/Logs/maintenance/editor_cleanup.log" || fail 'live deletion missing from audit'
[[ ! -e $old_log ]] || fail 'live cleanup left stale log in place'

# Preview archive retention without starting a backup or writing an archive.
mkdir -p "$HOME/Backups"
for day in 1 2 3 4 5 6; do
	archive="$HOME/Backups/documents_backup_2020010${day}_000000.tar.gz"
	: >"$archive"
	touch -t "2020010${day}0000" "$archive"
done
bash "$TEST_DIR/maintenance/bin/document_backup.sh" --dry-run >"$TEST_DIR/backup.log" 2>&1
grep -Eq 'Would remove: .*documents_backup_20200101_000000.tar.gz' "$TEST_DIR/backup.log" || fail 'backup preview did not list old archives'
[[ $(find "$HOME/Backups" -mindepth 1 | wc -l) -eq 6 ]] || fail 'backup preview modified backup directory'

# Check that a status probe failure cannot trigger service changes or prompt.
export CALL_LOG="$TEST_DIR/launchd.calls"
cat >"$TEST_DIR/mock/launchctl" <<'MOCK'
#!/bin/bash
printf 'launchctl %s\n' "$*" >>"$CALL_LOG"
exit 1
MOCK
cat >"$TEST_DIR/mock/sudo" <<'MOCK'
#!/bin/bash
printf 'sudo %s\n' "$*" >>"$CALL_LOG"
exit 1
MOCK
cat >"$TEST_DIR/mock/pgrep" <<'MOCK'
#!/bin/bash
exit 1
MOCK
chmod +x "$TEST_DIR/mock/"*
AUTOMATED_RUN=1 bash "$TEST_DIR/maintenance/bin/service_monitor.sh" >"$TEST_DIR/service.log" 2>&1
[[ $(grep -c '^sudo -n launchctl print-disabled ' "$CALL_LOG") -eq 2 ]] || fail 'sudo fallback not non-interactive'
if grep -q ' disable ' "$CALL_LOG"; then
	fail 'service was changed after failed status check'
fi
grep -Fq 'Launchd domains skipped: 2' "$TEST_DIR/service.log" || fail 'the report omitted skipped checks'

# A signal runs the EXIT handler even with a quote in the installation path.
lock_fixture="$TEST_DIR/O'Brien"
mkdir -p "$lock_fixture/lib"
cp "$TEST_DIR/maintenance/lib/"{config,common}.sh "$lock_fixture/lib/"
rc=0
bash -c '
	source "$1/lib/common.sh"
	with_lock guardrail
	[[ -d $1/tmp/guardrail.lock ]] || exit 2
	kill -TERM "$$"
' _ "$lock_fixture" || rc=$?
[[ $rc -eq 143 && ! -e $lock_fixture/tmp/guardrail.lock ]] || fail 'signal left a lock or lost the interrupt status'

printf '%s\n' 'PASS: config trust, cleanup and backup previews, audit logs, lock cleanup, and non-interactive launchd checks'
