#!/usr/bin/env bash
#
# Regression tests for macOS maintenance LaunchAgent & script recovery:
#   (Note: gitnexus_auto_sync_once.sh and trunk_upgrade_guarded.sh guard behavior is
#    tested in tests/test_repo_maintenance_guard.py and tests/test_gitnexus_wrapper_gate.py.)
#   3. brew_maintenance.sh low-disk pre-cleanup and critical-disk upgrade skip
#   4. screencapture_nag_remover.sh headless FDA guard & file:// bundle skipping
#   5. maintenance/install.sh enable+bootstrap & health_check.sh launchctl column/plist audit

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_DIR="$(mktemp -d 2>/dev/null || mktemp -d -t 'test-maint-recovery')"
cleanup() {
	chmod -R u+w "$TEST_DIR" 2>/dev/null || true
	rm -rf "$TEST_DIR"
}
trap cleanup EXIT

PASS=0
FAIL=0

pass() {
	echo "PASS: $1"
	PASS=$((PASS + 1))
}

fail() {
	echo "FAIL: $1"
	FAIL=$((FAIL + 1))
}

assert_grep() {
	local label="$1" pattern="$2" file="$3"
	if grep -qE "$pattern" "$file" 2>/dev/null; then
		pass "$label"
	else
		fail "$label (missing '$pattern' in $file)"
	fi
}

assert_not_grep() {
	local label="$1" pattern="$2" file="$3"
	if ! grep -qE "$pattern" "$file" 2>/dev/null; then
		pass "$label"
	else
		fail "$label (unexpected '$pattern' in $file)"
	fi
}

echo "=== 3. Testing brew_maintenance.sh disk-space guards ==="

BREW_SANDBOX="$TEST_DIR/brew_sandbox"
BREW_MOCK_BIN="$BREW_SANDBOX/mock_bin"
mkdir -p "$BREW_MOCK_BIN" "$BREW_SANDBOX/logs1" "$BREW_SANDBOX/logs2"

cat >"$BREW_MOCK_BIN/brew" <<'EOF'
#!/usr/bin/env bash
echo "brew $*" >> "${BREW_CALL_LOG}"
case "${1-}" in
	doctor) echo "Your system is ready to brew." ;;
	outdated)
		if [[ "$*" == *"--json=v2"* ]]; then
			echo '{"formulae":[{"name":"jq"}],"casks":[]}'
		else
			echo "jq"
		fi
		;;
	--caskroom) echo "" ;;
	services) echo "Name Status User File" ;;
	*) ;;
esac
exit 0
EOF
chmod +x "$BREW_MOCK_BIN/brew"

BREW_CALLS_1="$BREW_SANDBOX/calls1.log"
: >"$BREW_CALLS_1"
PATH="$BREW_MOCK_BIN:$PATH" HOME="$BREW_SANDBOX" LOG_DIR="$BREW_SANDBOX/logs1" \
	BREW_CALL_LOG="$BREW_CALLS_1" BREW_FREE_DISK_MB_OVERRIDE="5000" MAINTENANCE_NO_NOTIFY="1" \
	bash "$REPO_ROOT/maintenance/bin/brew_maintenance.sh" >"$BREW_SANDBOX/out1.log" 2>&1

FIRST_BREW_CMD="$(head -n 1 "$BREW_CALLS_1")"
if [[ $FIRST_BREW_CMD == "brew autoremove" ]]; then
	pass "low disk (<10GB) triggers pre-upgrade brew autoremove before brew update"
else
	fail "expected first brew call to be 'brew autoremove', got '$FIRST_BREW_CMD'"
fi
assert_grep "packages still upgraded when disk >= 2GB" "^brew upgrade$" "$BREW_CALLS_1"

BREW_CALLS_2="$BREW_SANDBOX/calls2.log"
: >"$BREW_CALLS_2"
PATH="$BREW_MOCK_BIN:$PATH" HOME="$BREW_SANDBOX" LOG_DIR="$BREW_SANDBOX/logs2" \
	BREW_CALL_LOG="$BREW_CALLS_2" BREW_FREE_DISK_MB_OVERRIDE="1024" MAINTENANCE_NO_NOTIFY="1" \
	bash "$REPO_ROOT/maintenance/bin/brew_maintenance.sh" >"$BREW_SANDBOX/out2.log" 2>&1

assert_grep "critical disk (<2GB) logs upgrade skip" "Critically low free disk space" "$BREW_SANDBOX/logs2/brew_maintenance.log"
assert_grep "critical disk (<2GB) reports skipped upgrades status instead of up to date" "Skipped upgrades due to critically low disk space \(1024 MB free\)" "$BREW_SANDBOX/logs2/brew_maintenance.log"
assert_not_grep "critical disk (<2GB) skips brew upgrade" "^brew upgrade" "$BREW_CALLS_2"

echo "=== 4. Testing screencapture_nag_remover.sh headless FDA guard ==="

if [[ "$(uname -s)" == "Darwin" ]]; then
	SC_DIR="$TEST_DIR/sc_sandbox"
	SC_RO="$SC_DIR/readonly"
	mkdir -p "$SC_RO" "$SC_DIR/logs"
	chmod 500 "$SC_RO"
	sc_rc=0
	HOME="$SC_DIR" LOG_DIR="$SC_DIR/logs" AUTOMATED_RUN="1" \
		SCREENCAPTURE_APPROVALS_PLIST="$SC_RO/ScreenCaptureApprovals.plist" \
		bash "$REPO_ROOT/maintenance/bin/screencapture_nag_remover.sh" >"$SC_DIR/sc.out" 2>&1 || sc_rc=$?
	chmod 700 "$SC_RO"
	if [[ $sc_rc -eq 1 ]]; then
		pass "screencapture_nag_remover exits 1 cleanly when FDA/plist access is denied"
	else
		fail "expected exit 1 on unwritable plist, got $sc_rc"
	fi
	assert_grep "FDA guidance emitted to stderr" "Full Disk Access permissions are missing" "$SC_DIR/sc.out"
fi

echo "=== 5. Testing maintenance/install.sh & health_check.sh agent diagnostics ==="

INST_SANDBOX="$TEST_DIR/inst_sandbox"
INST_DIR="$INST_SANDBOX/Maintenance"
INST_LOGS="$INST_SANDBOX/Logs"
INST_AGENTS="$INST_SANDBOX/LaunchAgents"
INST_MOCK_BIN="$INST_SANDBOX/mock_bin"
mkdir -p "$INST_MOCK_BIN"

LCTL_CALLS="$INST_SANDBOX/launchctl.calls"
: >"$LCTL_CALLS"
cat >"$INST_MOCK_BIN/launchctl" <<'EOF'
#!/usr/bin/env bash
echo "launchctl $*" >> "${LCTL_CALLS}"
if [[ "${1-}" == "list" ]]; then
	cat <<'LIST'
PID	Status	Label
-	0	com.abhimehrotra.maint.healthcheck
-	127	com.abhimehrotra.maint.brew
85917	143	com.speedybee.media.server
LIST
fi
exit 0
EOF
chmod +x "$INST_MOCK_BIN/launchctl"
for mock_cmd in ping sysctl pgrep log; do
	cat >"$INST_MOCK_BIN/$mock_cmd" <<'EOF'
#!/usr/bin/env bash
echo "0"
exit 0
EOF
	chmod +x "$INST_MOCK_BIN/$mock_cmd"
done
cat >"$INST_MOCK_BIN/uptime" <<'EOF'
#!/usr/bin/env bash
echo " 12:00PM  up 1 day, 1 user, load averages: 0.40 0.40 0.40"
EOF
chmod +x "$INST_MOCK_BIN/uptime"
cat >"$INST_MOCK_BIN/brew" <<'EOF'
#!/usr/bin/env bash
echo "Your system is ready to brew."
EOF
chmod +x "$INST_MOCK_BIN/brew"

PATH="$INST_MOCK_BIN:$PATH" HOME="$INST_SANDBOX" INSTALL_DIR="$INST_DIR" LOG_DIR="$INST_LOGS" \
	LAUNCHAGENTS_DIR="$INST_AGENTS" SKIP_REPO_LAUNCHD_SYNC="1" LCTL_CALLS="$LCTL_CALLS" \
	bash "$REPO_ROOT/maintenance/install.sh" >"$INST_SANDBOX/install.out" 2>&1

REPO_SCRIPT_COUNT="$(find "$REPO_ROOT/maintenance/bin" -maxdepth 1 -type f -name '*.sh' | wc -l | tr -d ' ')"
INSTALLED_SCRIPT_COUNT="$(find "$INST_DIR/bin" -maxdepth 1 -type f -name '*.sh' | wc -l | tr -d ' ')"
if [[ $REPO_SCRIPT_COUNT -eq $INSTALLED_SCRIPT_COUNT ]]; then
	pass "install.sh deployed all $INSTALLED_SCRIPT_COUNT maintenance bin/*.sh scripts"
else
	fail "expected $REPO_SCRIPT_COUNT installed scripts, got $INSTALLED_SCRIPT_COUNT"
fi

if [[ -f "$INST_DIR/bin/repo_maintenance_guard.py" && -x "$INST_DIR/bin/repo_maintenance_guard.py" ]]; then
	pass "install.sh deployed executable repo_maintenance_guard.py"
else
	fail "install.sh did not deploy executable repo_maintenance_guard.py"
fi

DEPLOY_DEST="$TEST_DIR/deploy_sandbox"
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" >"$TEST_DIR/deploy.out" 2>&1
if [[ -f "$DEPLOY_DEST/bin/repo_maintenance_guard.py" && -x "$DEPLOY_DEST/bin/repo_maintenance_guard.py" ]]; then
	pass "deploy_maintenance.sh preserves +x on repo_maintenance_guard.py"
else
	fail "deploy_maintenance.sh failed to deploy executable repo_maintenance_guard.py"
fi
if [[ -f "$DEPLOY_DEST/lib/state.sh" && ! -x "$DEPLOY_DEST/lib/state.sh" ]]; then
	pass "deploy_maintenance.sh preserves tracked 100644 on lib/state.sh"
else
	fail "deploy_maintenance.sh made tracked 100644 lib/state.sh executable"
fi

# Mode-only drift in the other direction: tracked 100644 must repair 0755 -> 0644.
chmod 755 "$DEPLOY_DEST/lib/state.sh"
mode_check_rc=0
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" --check >"$TEST_DIR/deploy_lib_mode_check.out" 2>&1 || mode_check_rc=$?
if [[ $mode_check_rc -eq 1 ]]; then
	pass "deploy_maintenance.sh --check detects 0755 mode drift on tracked 100644 .sh"
else
	fail "expected exit 1 on tracked 100644 mode drift, got $mode_check_rc"
fi
assert_grep "deploy_maintenance.sh --check labels tracked 100644 mode drift" "drift \(mode\): lib/state\.sh" "$TEST_DIR/deploy_lib_mode_check.out"
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" --dry-run >"$TEST_DIR/deploy_lib_mode_dry.out" 2>&1
assert_grep "deploy_maintenance.sh --dry-run reports tracked 100644 mode update" "would update \(mode\): lib/state\.sh" "$TEST_DIR/deploy_lib_mode_dry.out"
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" >"$TEST_DIR/deploy_lib_mode_fix.out" 2>&1
if [[ ! -x "$DEPLOY_DEST/lib/state.sh" ]]; then
	pass "deploy_maintenance.sh repairs 0755 -> 0644 on tracked lib/state.sh"
else
	fail "deploy_maintenance.sh left tracked 100644 lib/state.sh executable"
fi

# Mode-only drift: byte-identical repo_maintenance_guard.py stuck at 0644 must be detected & repaired
chmod 644 "$DEPLOY_DEST/bin/repo_maintenance_guard.py"
mode_check_rc=0
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" --check >"$TEST_DIR/deploy_mode_check.out" 2>&1 || mode_check_rc=$?
if [[ $mode_check_rc -eq 1 ]]; then
	pass "deploy_maintenance.sh --check detects 0644 mode drift on byte-identical .py"
else
	fail "expected exit 1 on 0644 mode drift, got $mode_check_rc"
fi
assert_grep "deploy_maintenance.sh --check labels mode drift" "drift \(mode\): bin/repo_maintenance_guard\.py" "$TEST_DIR/deploy_mode_check.out"
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" --dry-run >"$TEST_DIR/deploy_mode_dry.out" 2>&1
assert_grep "deploy_maintenance.sh --dry-run reports mode update" "would update \(mode\): bin/repo_maintenance_guard\.py" "$TEST_DIR/deploy_mode_dry.out"
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" >"$TEST_DIR/deploy_mode_fix.out" 2>&1
if [[ -x "$DEPLOY_DEST/bin/repo_maintenance_guard.py" ]]; then
	pass "deploy_maintenance.sh repairs 0644 -> 0755 on byte-identical .py"
else
	fail "deploy_maintenance.sh left repo_maintenance_guard.py non-executable"
fi
env MAINTENANCE_INSTALL_DIR="$DEPLOY_DEST" REPO_ROOT="$REPO_ROOT" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" --check >"$TEST_DIR/deploy_mode_ok.out" 2>&1
pass "deploy_maintenance.sh --check passes after mode repair"

# Symlink migration: indexed 100755 and 100644 files must retain their modes
# without touching the source files.
SYM_SRC_REPO="$TEST_DIR/symlink_src_repo"
mkdir -p "$SYM_SRC_REPO/maintenance/bin" "$SYM_SRC_REPO/maintenance/lib"
cp "$REPO_ROOT/maintenance/bin/repo_maintenance_guard.py" "$SYM_SRC_REPO/maintenance/bin/repo_maintenance_guard.py"
chmod 755 "$SYM_SRC_REPO/maintenance/bin/repo_maintenance_guard.py"
cp "$REPO_ROOT/maintenance/lib/state.sh" "$SYM_SRC_REPO/maintenance/lib/state.sh"
chmod 644 "$SYM_SRC_REPO/maintenance/lib/state.sh"
printf "# sample\n" >"$SYM_SRC_REPO/maintenance/README.md"
chmod 644 "$SYM_SRC_REPO/maintenance/README.md"
git -C "$SYM_SRC_REPO" init -q
git -C "$SYM_SRC_REPO" add \
	maintenance/bin/repo_maintenance_guard.py maintenance/lib/state.sh maintenance/README.md
SYM_DEST="$TEST_DIR/symlink_dest"
ln -s "$SYM_SRC_REPO/maintenance" "$SYM_DEST"
env MAINTENANCE_INSTALL_DIR="$SYM_DEST" REPO_ROOT="$SYM_SRC_REPO" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" --dry-run >"$TEST_DIR/deploy_sym_dry.out" 2>&1
assert_grep "deploy_maintenance.sh --dry-run reports symlink replacement" "would replace symlink" "$TEST_DIR/deploy_sym_dry.out"
env MAINTENANCE_INSTALL_DIR="$SYM_DEST" REPO_ROOT="$SYM_SRC_REPO" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" >"$TEST_DIR/deploy_sym.out" 2>&1
if [[ ! -L $SYM_DEST && -d $SYM_DEST ]]; then
	pass "deploy_maintenance.sh replaced symlink with real directory"
else
	fail "deploy_maintenance.sh left $SYM_DEST as a symlink or non-directory"
fi
if [[ -x "$SYM_DEST/bin/repo_maintenance_guard.py" ]]; then
	pass "deploy_maintenance.sh preserved tracked 100755 on migrated repo_maintenance_guard.py"
else
	fail "migrated repo_maintenance_guard.py lost its tracked executable mode"
fi
if [[ -f "$SYM_DEST/lib/state.sh" && ! -x "$SYM_DEST/lib/state.sh" ]]; then
	pass "deploy_maintenance.sh preserved tracked 100644 during symlink migration"
else
	fail "migrated lib/state.sh did not preserve tracked 100644"
fi
if [[ -x "$SYM_SRC_REPO/maintenance/bin/repo_maintenance_guard.py" && ! -x "$SYM_SRC_REPO/maintenance/lib/state.sh" ]]; then
	pass "deploy_maintenance.sh left source modes untouched during symlink migration"
else
	fail "deploy_maintenance.sh modified source file modes during symlink migration"
fi
env MAINTENANCE_INSTALL_DIR="$SYM_DEST" REPO_ROOT="$SYM_SRC_REPO" \
	bash "$REPO_ROOT/scripts/deploy_maintenance.sh" --check >"$TEST_DIR/deploy_sym_check.out" 2>&1
pass "deploy_maintenance.sh --check passes after symlink migration"

ENABLE_COUNT="$(grep -c '^launchctl enable gui/' "$LCTL_CALLS" || true)"
BOOTSTRAP_COUNT="$(grep -c '^launchctl bootstrap gui/' "$LCTL_CALLS" || true)"
if [[ $ENABLE_COUNT -eq 11 && $BOOTSTRAP_COUNT -eq 11 ]]; then
	pass "install.sh enabled and bootstrapped all 11 maintenance LaunchAgents"
else
	fail "expected 11 enable and 11 bootstrap calls, got enable=$ENABLE_COUNT bootstrap=$BOOTSTRAP_COUNT"
fi

# Delete brew_maintenance.sh from installed bin to verify health_check.sh catches exit=127, missing target, and unloaded agents
rm -f "$INST_DIR/bin/brew_maintenance.sh"
PATH="$INST_MOCK_BIN:$PATH" HOME="$INST_SANDBOX" LOG_DIR="$INST_LOGS" \
	LAUNCHAGENTS_DIR="$INST_AGENTS" AUTOMATED_RUN="1" LCTL_CALLS="$LCTL_CALLS" \
	MAINTENANCE_NO_NOTIFY="1" \
	bash "$INST_DIR/bin/health_check.sh" >"$INST_SANDBOX/hc.out" 2>&1

assert_grep "health_check detects non-zero exit code in column 2" "com\.abhimehrotra\.maint\.brew\(exit=127\)" "$INST_LOGS/health_check.log"
assert_not_grep "health_check ignores historical exit code on currently running KeepAlive daemon" "com\.speedybee\.media\.server" "$INST_LOGS/health_check.log"
assert_grep "health_check detects missing ProgramArguments script" "com\.abhimehrotra\.maint\.brew\(missing:" "$INST_LOGS/health_check.log"
assert_grep "health_check detects unloaded LaunchAgent plist" "com\.abhimehrotra\.maint\.weekly\(unloaded\)" "$INST_LOGS/health_check.log"

echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[[ $FAIL -eq 0 ]]
