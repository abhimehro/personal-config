#!/usr/bin/env bash
#
# Regression tests for macOS maintenance LaunchAgent & script recovery:
#   1. gitnexus_auto_sync_once.sh stale-PID recovery vs live-PID refusal
#   2. trunk_upgrade_guarded.sh remote fast-forward, stale commit reset, dirty skip, lrc attest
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

echo "=== 1. Testing gitnexus_auto_sync_once.sh stale-watcher recovery ==="

GN_HOME="$TEST_DIR/gn_home"
GN_WATCH="$GN_HOME/.gitnexus/watch"
GN_LOGS="$GN_HOME/logs"
mkdir -p "$GN_WATCH" "$GN_LOGS" "$GN_HOME/.ssh"

cat >"$GN_HOME/.gitnexus/watch_config.yml" <<'EOF'
max_concurrency: 1
sync_interval_minutes: 35791
EOF

for repo_name in personal-config ctrld-sync Seatek_Analysis; do
	mkdir -p "$GN_HOME/dev/.gitnexus-auto-sync/github.com/abhimehro/$repo_name"
	printf '{"embeddings": true}\n' >"$GN_HOME/dev/.gitnexus-auto-sync/github.com/abhimehro/$repo_name/.gitnexusrc"
done

GN_STUBS="$GN_HOME/stubs.sh"
cat >"$GN_STUBS" <<'EOF'
timeout() {
	shift
	case "$1" in
		env) return 0 ;;
		ssh)
			echo "Hi user! You've successfully authenticated, but GitHub does not provide shell access."
			return 1
			;;
		*) "$@"; return $? ;;
	esac
}
EOF

FAKE_GN="$GN_HOME/fake-gitnexus"
cat >"$FAKE_GN" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
WATCH_DIR="$HOME/.gitnexus/watch"
case "${1-} ${2-}" in
	"auto-sync status")
		if [[ -f "$WATCH_DIR/running.flag" ]]; then
			echo "state=running pid=42424 config=$HOME/.gitnexus/watch_config.yml"
		elif [[ -f "$WATCH_DIR/watch.pid" ]]; then
			p="$(tr -d '[:space:]' <"$WATCH_DIR/watch.pid")"
			echo "state=stale pid=$p config=$HOME/.gitnexus/watch_config.yml message=pid file exists but process is not running"
		else
			echo "state=stopped config=$HOME/.gitnexus/watch_config.yml"
		fi
		;;
	"auto-sync stop")
		rm -f "$WATCH_DIR/running.flag"
		;;
	"auto-sync start")
		touch "$WATCH_DIR/running.flag"
		cat >"$WATCH_DIR/project_commit_info.txt" <<'OUT'
remote: git@github.com:abhimehro/personal-config.git
status: skipped
OUT
		echo "[auto-sync] Watch loop finished: 1 checked"
		while [[ -f "$WATCH_DIR/running.flag" ]]; do
			sleep 0.1
		done
		;;
	*)
		exit 99
		;;
esac
EOF
chmod +x "$FAKE_GN"

# Spawn and reap a short-lived process to get a guaranteed-dead PID
bash -c 'exit 0' &
DEAD_PID=$!
wait "$DEAD_PID" || true

printf '%s\n' "$DEAD_PID" >"$GN_WATCH/watch.pid"
touch "$GN_WATCH/watch.mutex" "$GN_WATCH/watch.owner.json" "$GN_WATCH/watch.status.json"

GN_SOCK="$GN_HOME/.ssh/1password-agent.sock"
python3 - "$GN_SOCK" "$REPO_ROOT/maintenance/bin/gitnexus_auto_sync_once.sh" "$GN_HOME" "$GN_LOGS" "$GN_STUBS" "$FAKE_GN" "$TEST_DIR/gn_stale.out" <<'PY'
import os, socket, subprocess, sys
sock_path, wrapper, home, log_dir, stubs, fake_gn, out_path = sys.argv[1:]
with socket.socket(socket.AF_UNIX) as s:
    s.bind(sock_path)
    env = os.environ.copy()
    env.update({
        "HOME": home,
        "GITNEXUS_HOME": f"{home}/.gitnexus",
        "LOG_DIR": log_dir,
        "BASH_ENV": stubs,
        "GITNEXUS_BIN": fake_gn,
        "GITNEXUS_SKIP_PGREP_CHECK": "1",
        "GITNEXUS_AUTO_SYNC_POLL_SECONDS": "1",
    })
    res = subprocess.run(["/bin/bash", wrapper, "--manual"], env=env, capture_output=True, text=True, timeout=20)
    with open(out_path, "w") as fh:
        fh.write(f"RC={res.returncode}\n" + res.stdout + res.stderr)
PY

assert_grep "stale dead-PID auto-sync run exits 0" "^RC=0$" "$TEST_DIR/gn_stale.out"
assert_grep "stale recovery logged" "Recovering stale watcher state" "$TEST_DIR/gn_stale.out"
assert_grep "cycle finishes in stopped state" "watcher_state=stopped" "$TEST_DIR/gn_stale.out"
BACKUP_PID_COUNT="$(find "$GN_WATCH" -path "*/stale-backup.*/watch.pid" | wc -l | tr -d ' ')"
if [[ $BACKUP_PID_COUNT -eq 1 ]]; then
	pass "dead watch.pid archived to stale-backup directory"
else
	fail "expected 1 archived watch.pid, got $BACKUP_PID_COUNT"
fi

# Case 1b: live GitNexus watcher PID in watch.pid must refuse forced cleanup
python3 -c 'import time, sys; time.sleep(30)' "gitnexus auto-sync start" &
LIVE_GN_PID=$!
trap 'kill "$LIVE_GN_PID" 2>/dev/null || true; cleanup' EXIT
printf '%s\n' "$LIVE_GN_PID" >"$GN_WATCH/watch.pid"
python3 - "$GN_SOCK" "$REPO_ROOT/maintenance/bin/gitnexus_auto_sync_once.sh" "$GN_HOME" "$GN_LOGS" "$GN_STUBS" "$FAKE_GN" "$TEST_DIR/gn_live.out" <<'PY'
import os, socket, subprocess, sys
sock_path, wrapper, home, log_dir, stubs, fake_gn, out_path = sys.argv[1:]
if os.path.exists(sock_path):
    os.unlink(sock_path)
with socket.socket(socket.AF_UNIX) as s:
    s.bind(sock_path)
    env = os.environ.copy()
    env.update({
        "HOME": home,
        "GITNEXUS_HOME": f"{home}/.gitnexus",
        "LOG_DIR": log_dir,
        "BASH_ENV": stubs,
        "GITNEXUS_BIN": fake_gn,
        "GITNEXUS_SKIP_PGREP_CHECK": "1",
    })
    res = subprocess.run(["/bin/bash", wrapper, "--manual"], env=env, capture_output=True, text=True, timeout=20)
    with open(out_path, "w") as fh:
        fh.write(f"RC={res.returncode}\n" + res.stdout + res.stderr)
PY
kill "$LIVE_GN_PID" 2>/dev/null || true
wait "$LIVE_GN_PID" 2>/dev/null || true

assert_grep "stale with live GitNexus PID refuses cleanup (RC=1)" "^RC=1$" "$TEST_DIR/gn_live.out"
assert_grep "live PID refusal logged" "GitNexus auto-sync process is still alive" "$TEST_DIR/gn_live.out"
if [[ -f "$GN_WATCH/watch.pid" ]]; then
	pass "live watch.pid left untouched"
else
	fail "live watch.pid was removed"
fi

# Case 1c: recycled PID belonging to an unrelated process ($$) is treated as dead and recovered
printf '%s\n' "$$" >"$GN_WATCH/watch.pid"
python3 - "$GN_SOCK" "$REPO_ROOT/maintenance/bin/gitnexus_auto_sync_once.sh" "$GN_HOME" "$GN_LOGS" "$GN_STUBS" "$FAKE_GN" "$TEST_DIR/gn_recycled.out" <<'PY'
import os, socket, subprocess, sys
sock_path, wrapper, home, log_dir, stubs, fake_gn, out_path = sys.argv[1:]
if os.path.exists(sock_path):
    os.unlink(sock_path)
with socket.socket(socket.AF_UNIX) as s:
    s.bind(sock_path)
    env = os.environ.copy()
    env.update({
        "HOME": home,
        "GITNEXUS_HOME": f"{home}/.gitnexus",
        "LOG_DIR": log_dir,
        "BASH_ENV": stubs,
        "GITNEXUS_BIN": fake_gn,
        "GITNEXUS_SKIP_PGREP_CHECK": "1",
        "GITNEXUS_AUTO_SYNC_POLL_SECONDS": "1",
    })
    res = subprocess.run(["/bin/bash", wrapper, "--manual"], env=env, capture_output=True, text=True, timeout=20)
    with open(out_path, "w") as fh:
        fh.write(f"RC={res.returncode}\n" + res.stdout + res.stderr)
PY
assert_grep "recycled unrelated PID is recovered cleanly (RC=0)" "^RC=0$" "$TEST_DIR/gn_recycled.out"
assert_grep "recycled PID identity mismatch logged" "belongs to an unrelated process" "$TEST_DIR/gn_recycled.out"

echo "=== 2. Testing trunk_upgrade_guarded.sh remote sync & hook safety ==="

TRUNK_SANDBOX="$TEST_DIR/trunk_sandbox"
TRUNK_MOCK_BIN="$TRUNK_SANDBOX/mock_bin"
TRUNK_LOGS="$TRUNK_SANDBOX/logs"
mkdir -p "$TRUNK_MOCK_BIN" "$TRUNK_LOGS"

cat >"$TRUNK_MOCK_BIN/trunk" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
echo "trunk $*" >> "${TRUNK_CALL_LOG}"
if [[ "${1-}" == "upgrade" && "${2-}" == "-y" ]]; then
	cat >.trunk/trunk.yaml <<'YAML'
version: 0.1
lint:
  enabled:
    # PINACT-PIN: Always revert to pinact@5.0.2
    - pinact@5.0.2
    - shellcheck@0.11.0
YAML
	exit 0
fi
exit 0
EOF
chmod +x "$TRUNK_MOCK_BIN/trunk"

cat >"$TRUNK_MOCK_BIN/lrc" <<'EOF'
#!/usr/bin/env bash
echo "lrc $*" >> "${TRUNK_CALL_LOG}"
exit 0
EOF
chmod +x "$TRUNK_MOCK_BIN/lrc"

git init --bare --initial-branch=main -q "$TRUNK_SANDBOX/origin.git"
git clone -q "$TRUNK_SANDBOX/origin.git" "$TRUNK_SANDBOX/seed"
git -C "$TRUNK_SANDBOX/seed" checkout -q -B main
git -C "$TRUNK_SANDBOX/seed" config user.email "test@example.com"
git -C "$TRUNK_SANDBOX/seed" config user.name "Test Bot"
mkdir -p "$TRUNK_SANDBOX/seed/.trunk"
cat >"$TRUNK_SANDBOX/seed/.trunk/trunk.yaml" <<'EOF'
version: 0.1
lint:
  enabled:
    # PINACT-PIN: Always revert to pinact@4.1.1
    - pinact@4.1.1
    - shellcheck@0.10.0
EOF
git -C "$TRUNK_SANDBOX/seed" -c commit.gpgsign=false add .trunk/trunk.yaml
git -C "$TRUNK_SANDBOX/seed" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -q -m "init"
git -C "$TRUNK_SANDBOX/seed" -c core.hooksPath=/dev/null push -q -u origin main

# Clone local repo, add a stranded unpushed trunk-upgrade commit, while origin advances
git clone -q "$TRUNK_SANDBOX/origin.git" "$TRUNK_SANDBOX/local_repo"
git -C "$TRUNK_SANDBOX/local_repo" config user.email "test@example.com"
git -C "$TRUNK_SANDBOX/local_repo" config user.name "Test Bot"
git -C "$TRUNK_SANDBOX/local_repo" config core.hooksPath /dev/null

echo "readme" >"$TRUNK_SANDBOX/seed/README.md"
git -C "$TRUNK_SANDBOX/seed" add README.md
git -C "$TRUNK_SANDBOX/seed" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -q -m "docs: advance origin"
git -C "$TRUNK_SANDBOX/seed" -c core.hooksPath=/dev/null push -q origin main

sed -i.bak 's/shellcheck@0.10.0/shellcheck@0.10.1/' "$TRUNK_SANDBOX/local_repo/.trunk/trunk.yaml"
rm -f "$TRUNK_SANDBOX/local_repo/.trunk/trunk.yaml.bak"
git -C "$TRUNK_SANDBOX/local_repo" add .trunk/trunk.yaml
git -C "$TRUNK_SANDBOX/local_repo" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -q \
	-m "chore(trunk): upgrade linters and tools, pin pinact at 4.1.1"

TRUNK_HOME="$TRUNK_SANDBOX/home"
mkdir -p "$TRUNK_HOME"
TRUNK_CALL_LOG="$TRUNK_SANDBOX/calls.log"
: >"$TRUNK_CALL_LOG"

if HOME="$TRUNK_HOME" PATH="$TRUNK_MOCK_BIN:$PATH" LOG_DIR="$TRUNK_LOGS" TRUNK_CALL_LOG="$TRUNK_CALL_LOG" \
	bash "$REPO_ROOT/maintenance/bin/trunk_upgrade_guarded.sh" "$TRUNK_SANDBOX/local_repo" >"$TRUNK_SANDBOX/run1.out" 2>&1; then
	pass "trunk_upgrade_guarded recovers diverged stale upgrade commit and pushes"
else
	fail "trunk_upgrade_guarded failed on diverged stale upgrade commit"
	cat "$TRUNK_SANDBOX/run1.out"
fi

assert_grep "pinact pin restored to 4.1.1" "^[[:space:]]*- pinact@4\.1\.1$" "$TRUNK_SANDBOX/local_repo/.trunk/trunk.yaml"
assert_grep "pinact comment restored to 4.1.1" "revert to pinact@4\.1\.1" "$TRUNK_SANDBOX/local_repo/.trunk/trunk.yaml"
assert_grep "lrc staged skip attestation invoked" "^lrc review --staged --skip$" "$TRUNK_CALL_LOG"
if [[ -f "$TRUNK_SANDBOX/local_repo/README.md" ]]; then
	pass "local_repo synced upstream README.md from origin/main"
else
	fail "local_repo missing upstream README.md after sync"
fi

# Colliding untracked file must be preserved by git reset --keep
git -C "$TRUNK_SANDBOX/seed" pull -q --ff-only origin main
echo "remote notes" >"$TRUNK_SANDBOX/seed/notes.txt"
git -C "$TRUNK_SANDBOX/seed" add notes.txt
git -C "$TRUNK_SANDBOX/seed" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -q -m "docs: add notes.txt"
git -C "$TRUNK_SANDBOX/seed" -c core.hooksPath=/dev/null push -q origin main
sed -i.bak 's/shellcheck@0.11.0/shellcheck@0.11.1/' "$TRUNK_SANDBOX/local_repo/.trunk/trunk.yaml"
rm -f "$TRUNK_SANDBOX/local_repo/.trunk/trunk.yaml.bak"
git -C "$TRUNK_SANDBOX/local_repo" add .trunk/trunk.yaml
git -C "$TRUNK_SANDBOX/local_repo" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -q \
	-m "chore(trunk): upgrade linters and tools, pin pinact at 4.1.1"
echo "local unsaved notes" >"$TRUNK_SANDBOX/local_repo/notes.txt"
: >"$TRUNK_CALL_LOG"
collision_rc=0
HOME="$TRUNK_HOME" PATH="$TRUNK_MOCK_BIN:$PATH" LOG_DIR="$TRUNK_LOGS" TRUNK_CALL_LOG="$TRUNK_CALL_LOG" \
	bash "$REPO_ROOT/maintenance/bin/trunk_upgrade_guarded.sh" "$TRUNK_SANDBOX/local_repo" >"$TRUNK_SANDBOX/run_collision.out" 2>&1 || collision_rc=$?
if [[ $collision_rc -ne 0 ]]; then
	pass "git reset --keep refuses reset when untracked file collides with origin"
else
	fail "expected non-zero exit on colliding untracked file"
fi
assert_grep "colliding untracked notes.txt content preserved intact" "^local unsaved notes$" "$TRUNK_SANDBOX/local_repo/notes.txt"
rm -f "$TRUNK_SANDBOX/local_repo/notes.txt"

# User-authored unpushed commit must NOT be reset and must NOT invoke trunk
echo "user feature" >>"$TRUNK_SANDBOX/local_repo/README.md"
git -C "$TRUNK_SANDBOX/local_repo" add README.md
git -C "$TRUNK_SANDBOX/local_repo" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -q -m "feat: local work"
USER_SHA="$(git -C "$TRUNK_SANDBOX/local_repo" rev-parse HEAD)"
: >"$TRUNK_CALL_LOG"

if HOME="$TRUNK_HOME" PATH="$TRUNK_MOCK_BIN:$PATH" LOG_DIR="$TRUNK_LOGS" TRUNK_CALL_LOG="$TRUNK_CALL_LOG" \
	bash "$REPO_ROOT/maintenance/bin/trunk_upgrade_guarded.sh" "$TRUNK_SANDBOX/local_repo" >"$TRUNK_SANDBOX/run2.out" 2>&1; then
	pass "trunk_upgrade_guarded exits 0 when skipping repo with user unpushed commits"
else
	fail "trunk_upgrade_guarded failed on user-ahead repo"
fi
AFTER_SHA="$(git -C "$TRUNK_SANDBOX/local_repo" rev-parse HEAD)"
if [[ $USER_SHA == "$AFTER_SHA" ]]; then
	pass "user unpushed commit preserved untouched"
else
	fail "user unpushed commit changed ($USER_SHA -> $AFTER_SHA)"
fi
if [[ ! -s $TRUNK_CALL_LOG ]]; then
	pass "user-ahead skip did not invoke trunk"
else
	fail "user-ahead skip unexpectedly invoked trunk: $(cat "$TRUNK_CALL_LOG")"
fi
assert_grep "skipped repo reported in final summary" "Skipped repos \(1\): local_repo" "$TRUNK_SANDBOX/run2.out"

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
