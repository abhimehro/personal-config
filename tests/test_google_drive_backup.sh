#!/usr/bin/env bash
#
# Unit tests for maintenance/bin/google_drive_backup.sh
# Mocks date; verifies dry-run behavior, fail-secure exclusion
# fallback, Monday skip, and argument handling.
# Exercise a temporary copy with isolated config and fake xattr/rsync binaries.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/maintenance/bin/google_drive_backup.sh"

TEST_DIR=$(mktemp -d 2>/dev/null || mktemp -d -t 'test-gdrive-backup')
trap 'rm -rf "$TEST_DIR"' EXIT

PASS=0
FAIL=0

check_exit() {
	local name="$1"
	local expected="$2"
	shift 2
	local actual=0
	"$@" >"$TEST_DIR/check.log" 2>&1 || actual=$?
	if [[ $actual -eq $expected ]]; then
		echo "PASS: $name"
		PASS=$((PASS + 1))
	else
		echo "FAIL: $name (expected exit $expected, got $actual)"
		cat "$TEST_DIR/check.log"
		FAIL=$((FAIL + 1))
	fi
}

check_output() {
	local name="$1"
	local pattern="$2"
	local logfile="$3"
	if grep -q "$pattern" "$logfile" 2>/dev/null; then
		echo "PASS: $name"
		PASS=$((PASS + 1))
	else
		echo "FAIL: $name (pattern '$pattern' not found)"
		FAIL=$((FAIL + 1))
	fi
}

# ---- mock bin ----
MOCK_BIN="$TEST_DIR/mock_bin"
mkdir -p "$MOCK_BIN"

# Mock date for day-of-week tests: returns Monday (1) for +%u
cat >"$MOCK_BIN/date_monday" <<'MOCK'
#!/bin/bash
if [[ "$*" == "+%u" ]]; then
    echo "1"
else
    exec /bin/date "$@"
fi
MOCK
chmod +x "$MOCK_BIN/date_monday"

# ---- shared mock home ----
MOCK_HOME="$TEST_DIR/home"
MOCK_HOME="$(cd "$TEST_DIR" && pwd -P)/home"
export HOME="$MOCK_HOME"
unset GDRIVE_ROOT GOOGLE_DRIVE_BACKUP_DEST MAINTENANCE_HOME FORCE_RUN
cloud="$HOME/Library/CloudStorage"
account="$cloud/GoogleDrive-test"
target="$account/My Drive/HomeBackup"
mkdir -p "$target" "$HOME/Documents" "$HOME/.config" "$TEST_DIR/bin" "$TEST_DIR/conf"
export CALLS="$TEST_DIR/calls"
cat >"$MOCK_BIN/xattr" <<'MOCK'
#!/bin/bash
[[ $1 != "${NO_MARKER:-}" ]] || exit 1
echo 'com.google.drivefs.item-id#S'
MOCK
cat >"$MOCK_BIN/rsync" <<'MOCK'
#!/bin/bash
echo "$*" >>"$CALLS"
exit "${MOCK_RC:-0}"
MOCK
chmod +x "$MOCK_BIN/xattr" "$MOCK_BIN/rsync"
sed -e "s|/usr/bin/xattr|$MOCK_BIN/xattr|g" -e "s|/usr/bin/rsync|$MOCK_BIN/rsync|g" "$SCRIPT" >"$TEST_DIR/bin/backup.sh"
SCRIPT="$TEST_DIR/bin/backup.sh"
if grep -Eq '/usr/bin/(rsync|xattr)' "$SCRIPT"; then exit 1; fi

# ---- Test 1: --help exits 0 ----
check_exit "--help exits 0" 0 \
	bash "$SCRIPT" --help

# ---- Test 2: unknown argument exits 2 ----
check_exit "unknown arg exits 2" 2 \
	bash "$SCRIPT" --bogus-flag

# ---- Test 3: --dry-run --light exits 0 (no backup paths needed) ----
if PATH="$MOCK_BIN:$PATH" HOME="$MOCK_HOME" FORCE_RUN=1 \
	bash "$SCRIPT" --dry-run --light \
	>"$TEST_DIR/t3.log" 2>&1; then
	echo "PASS: --dry-run --light exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: --dry-run --light exited non-zero"
	cat "$TEST_DIR/t3.log"
	FAIL=$((FAIL + 1))
fi

# ---- Test 4: missing excludes file triggers fail-secure fallback ----
# Pass a non-existent excludes file; script should warn and apply defaults
t4_exit=0
PATH="$MOCK_BIN:$PATH" HOME="$MOCK_HOME" FORCE_RUN=1 \
	bash "$SCRIPT" --dry-run --light \
	--excludes "$TEST_DIR/no_such_excludes.txt" \
	>"$TEST_DIR/t4.log" 2>&1 || t4_exit=$?
if [[ $t4_exit -eq 0 ]]; then
	echo "PASS: missing excludes exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: missing excludes exited $t4_exit (expected 0)"
	cat "$TEST_DIR/t4.log"
	FAIL=$((FAIL + 1))
fi

check_output "missing excludes triggers fallback warning" \
	"DEFAULT SECURITY EXCLUSIONS" "$TEST_DIR/t4.log"

# ---- Test 5: Monday light-mode skip (no FORCE_RUN) ----
# Mock date to return Monday; light mode should skip and exit 0
cp "$MOCK_BIN/date_monday" "$MOCK_BIN/date"
if PATH="$MOCK_BIN:$PATH" HOME="$MOCK_HOME" \
	bash "$SCRIPT" --dry-run --light \
	>"$TEST_DIR/t5.log" 2>&1; then
	echo "PASS: Monday skip exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: Monday skip exited non-zero"
	cat "$TEST_DIR/t5.log"
	FAIL=$((FAIL + 1))
fi

check_output "Monday skip prints skipping message" \
	"Skipping Light Backup on Monday" "$TEST_DIR/t5.log"
rm -f "$MOCK_BIN/date"

# ---- Test 6: FORCE_RUN=1 bypasses Monday skip ----
cp "$MOCK_BIN/date_monday" "$MOCK_BIN/date"
if PATH="$MOCK_BIN:$PATH" HOME="$MOCK_HOME" FORCE_RUN=1 \
	bash "$SCRIPT" --dry-run --light \
	>"$TEST_DIR/t6.log" 2>&1; then
	echo "PASS: FORCE_RUN=1 bypass exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: FORCE_RUN=1 bypass exited non-zero"
	cat "$TEST_DIR/t6.log"
	FAIL=$((FAIL + 1))
fi

# When FORCE_RUN=1, the script should NOT print the skipping message
if ! grep -q "Skipping Light Backup on Monday" "$TEST_DIR/t6.log" 2>/dev/null; then
	echo "PASS: FORCE_RUN=1 bypasses Monday skip"
	PASS=$((PASS + 1))
else
	echo "FAIL: FORCE_RUN=1 did not bypass Monday skip"
	FAIL=$((FAIL + 1))
fi
rm -f "$MOCK_BIN/date"

# ---- Test 7: --dry-run --full exits 0 ----
if PATH="$MOCK_BIN:$PATH" HOME="$MOCK_HOME" \
	bash "$SCRIPT" --dry-run --full \
	>"$TEST_DIR/t7.log" 2>&1; then
	echo "PASS: --dry-run --full exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: --dry-run --full exited non-zero"
	cat "$TEST_DIR/t7.log"
	FAIL=$((FAIL + 1))
fi

# Production flags against a sandbox only; invalid paths must not reach rsync.
export FORCE_RUN=1
: >"$CALLS"
check_exit "no destination marker" 1 env NO_MARKER="$target" /bin/bash "$SCRIPT" --run --no-delete
check_exit "no parent marker" 1 env NO_MARKER="$account/My Drive" /bin/bash "$SCRIPT" --run --no-delete
check_exit "missing destination" 1 /bin/bash "$SCRIPT" --run --no-delete --dest "$target/missing"
[[ ! -e $target/missing ]]
check_exit "outside provider" 1 env GOOGLE_DRIVE_BACKUP_DEST="$HOME/Documents" /bin/bash "$SCRIPT" --run --no-delete
check_exit "traversal" 1 /bin/bash "$SCRIPT" --dest "$target/../HomeBackup"
ln -s "$target" "$account/My Drive/alias"
check_exit "symlink" 1 /bin/bash "$SCRIPT" --dest "$account/My Drive/alias"
check_exit "missing account" 1 env GDRIVE_ROOT="$cloud/GoogleDrive-absent" /bin/bash "$SCRIPT"
mkdir -p "$cloud/GoogleDrive-second"
check_exit "ambiguous discovery" 1 /bin/bash "$SCRIPT"
[[ ! -s $CALLS ]]
# shellcheck disable=SC2016 # $HOME expands when google_drive_backup.sh sources config.env
echo 'GDRIVE_ROOT="$HOME/Library/CloudStorage/GoogleDrive-test"' >"$TEST_DIR/conf/config.env"
check_exit "configured account wins" 0 /bin/bash "$SCRIPT" --run --light --no-delete
[[ $(wc -l <"$CALLS") -eq 2 ]]
grep -Fq "$target/" "$CALLS"
if grep -Eq -- '--delete| -E ' "$CALLS"; then exit 1; fi
check_exit "environment overrides config" 1 env GDRIVE_ROOT="$cloud/GoogleDrive-absent" /bin/bash "$SCRIPT"
mkdir -p "$cloud/GoogleDrive-second/My Drive/OtherBackup"
check_exit "explicit Drive destination validates against its own account" 0 /bin/bash "$SCRIPT" --dest "$cloud/GoogleDrive-second/My Drive/OtherBackup" --dry-run --no-delete
check_exit "explicit local destination" 0 /bin/bash "$SCRIPT" --dest "$HOME/Documents" --dry-run --no-delete
check_exit "partial transfer fails" 1 env MOCK_RC=23 /bin/bash "$SCRIPT" --run --full --no-delete

# ---- Summary ----
echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[[ $FAIL -eq 0 ]]
