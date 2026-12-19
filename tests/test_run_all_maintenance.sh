#!/usr/bin/env bash
#
# Unit tests for maintenance/bin/run_all_maintenance.sh
# Mocks: sub-scripts for health, quick, weekly, and monthly modes.
#
# Pattern: script-copy + mock-sibling (see docs/TESTING.md for patterns)
# The orchestrator resolves sub-scripts relative to its own SCRIPT_DIR, so
# we copy it into a temp directory alongside mock siblings.  LOG_DIR is then
# automatically "$TEST_DIR/bin/../tmp" — no sed-patching required.

set -euo pipefail

# Ensure the orchestrator's installed-vs-repo log-dir heuristic is not biased
# by a developer's shell environment.
unset MAINTENANCE_HOME 2>/dev/null || true

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$REPO_ROOT/maintenance/bin/run_all_maintenance.sh"

TEST_DIR=$(mktemp -d 2>/dev/null || mktemp -d -t 'test-run-all-maint')
trap 'rm -rf "$TEST_DIR"' EXIT

PASS=0
FAIL=0

check_grep() {
	local name="$1" pattern="$2" file="$3"
	if grep -q "$pattern" "$file" 2>/dev/null; then
		echo "PASS: $name"
		PASS=$((PASS + 1))
	else
		echo "FAIL: $name (pattern '$pattern' not found in $file)"
		FAIL=$((FAIL + 1))
	fi
}

# ---- setup: place the orchestrator in a mock SCRIPT_DIR ----
# SCRIPT_DIR inside the copy = "$TEST_DIR/bin"
# LOG_DIR inside the copy   = "$TEST_DIR/bin/../tmp" = "$TEST_DIR/tmp"
MOCK_DIR="$TEST_DIR/bin"
LOG_TMP="$TEST_DIR/tmp"
mkdir -p "$MOCK_DIR"
cp "$SCRIPT" "$MOCK_DIR/run_all_maintenance.sh"

CALL_LOG="$TEST_DIR/calls.log"
ARGS_LOG="$TEST_DIR/args.log"

# Helper: create a mock sub-script that records its invocation and exits 0
make_mock_ok() {
	local name="$1"
	cat >"$MOCK_DIR/$name" <<MOCK
#!/usr/bin/env bash
echo "$name called" >> "$CALL_LOG"
printf '%s:%s:%s\n' "$name" "\$#" "\${1-}" >> "$ARGS_LOG"
exit 0
MOCK
	chmod +x "$MOCK_DIR/$name"
}

# Helper: create a mock sub-script that records its invocation and exits 1
make_mock_fail() {
	local name="$1"
	cat >"$MOCK_DIR/$name" <<MOCK
#!/usr/bin/env bash
echo "$name called (fail)" >> "$CALL_LOG"
exit 1
MOCK
	chmod +x "$MOCK_DIR/$name"
}

# Install success mocks for every sub-script the orchestrator may invoke
for s in health_check.sh quick_cleanup.sh brew_maintenance.sh \
	node_maintenance.sh google_drive_monitor.sh service_optimizer.sh \
	performance_optimizer.sh system_cleanup.sh editor_cleanup.sh \
	deep_cleaner.sh smart_scheduler.sh generate_error_summary.sh; do
	make_mock_ok "$s"
done

echo "=== Testing maintenance/bin/run_all_maintenance.sh ==="

# ---- Test 1: help flag exits 0 ----
if bash "$MOCK_DIR/run_all_maintenance.sh" help >"$TEST_DIR/t1.log" 2>&1; then
	echo "PASS: help exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: help exited non-zero"
	cat "$TEST_DIR/t1.log"
	FAIL=$((FAIL + 1))
fi

# ---- Test 2: unknown mode exits non-zero ----
t2_exit=0
bash "$MOCK_DIR/run_all_maintenance.sh" bogus-mode >"$TEST_DIR/t2.log" 2>&1 || t2_exit=$?
if [[ $t2_exit -ne 0 ]]; then
	echo "PASS: unknown mode exits non-zero"
	PASS=$((PASS + 1))
else
	echo "FAIL: unknown mode should exit non-zero"
	FAIL=$((FAIL + 1))
fi

# ---- Test 3: health mode dispatches to health_check.sh ----
: >"$CALL_LOG"
if bash "$MOCK_DIR/run_all_maintenance.sh" health >"$TEST_DIR/t3.log" 2>&1; then
	echo "PASS: health mode exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: health mode exited non-zero"
	cat "$TEST_DIR/t3.log"
	FAIL=$((FAIL + 1))
fi
check_grep "health mode calls health_check.sh" "health_check.sh called" "$CALL_LOG"
check_grep "health receives no empty argument" "^health_check.sh:0:$" "$ARGS_LOG"

# ---- Test 4: quick mode dispatches to quick_cleanup.sh ----
: >"$CALL_LOG"
if bash "$MOCK_DIR/run_all_maintenance.sh" quick >"$TEST_DIR/t4.log" 2>&1; then
	echo "PASS: quick mode exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: quick mode exited non-zero"
	cat "$TEST_DIR/t4.log"
	FAIL=$((FAIL + 1))
fi
check_grep "quick mode calls quick_cleanup.sh" "quick_cleanup.sh called" "$CALL_LOG"

# ---- Test 5: weekly mode dispatches to expected scripts ----
: >"$CALL_LOG"
if bash "$MOCK_DIR/run_all_maintenance.sh" weekly >"$TEST_DIR/t5.log" 2>&1; then
	echo "PASS: weekly mode exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: weekly mode exited non-zero"
	cat "$TEST_DIR/t5.log"
	FAIL=$((FAIL + 1))
fi
check_grep "weekly calls quick_cleanup.sh" "quick_cleanup.sh called" "$CALL_LOG"
check_grep "weekly calls node_maintenance.sh" "node_maintenance.sh called" "$CALL_LOG"
check_grep "weekly calls google_drive_monitor.sh" "google_drive_monitor.sh called" "$CALL_LOG"
check_grep "weekly calls service_optimizer.sh" "service_optimizer.sh called" "$CALL_LOG"
check_grep "weekly calls performance_optimizer.sh" "performance_optimizer.sh called" "$CALL_LOG"
check_grep "optimizer receives one explicit action" "^performance_optimizer.sh:1:optimize$" "$ARGS_LOG"

# ---- Test 6: default (no-args) mode runs weekly tasks ----
: >"$CALL_LOG"
if bash "$MOCK_DIR/run_all_maintenance.sh" >"$TEST_DIR/t6.log" 2>&1; then
	echo "PASS: default (no-args) mode exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: default (no-args) mode exited non-zero"
	cat "$TEST_DIR/t6.log"
	FAIL=$((FAIL + 1))
fi
check_grep "no-args calls quick_cleanup.sh" "quick_cleanup.sh called" "$CALL_LOG"
check_grep "no-args calls node_maintenance.sh" "node_maintenance.sh called" "$CALL_LOG"
check_grep "no-args calls google_drive_monitor.sh" "google_drive_monitor.sh called" "$CALL_LOG"
check_grep "no-args calls service_optimizer.sh" "service_optimizer.sh called" "$CALL_LOG"
check_grep "no-args calls performance_optimizer.sh" "performance_optimizer.sh called" "$CALL_LOG"

# ---- Test 7: monthly mode dispatches to expected scripts ----
: >"$CALL_LOG"
if bash "$MOCK_DIR/run_all_maintenance.sh" monthly >"$TEST_DIR/t7.log" 2>&1; then
	echo "PASS: monthly mode exits 0"
	PASS=$((PASS + 1))
else
	echo "FAIL: monthly mode exited non-zero"
	cat "$TEST_DIR/t7.log"
	FAIL=$((FAIL + 1))
fi
check_grep "monthly calls system_cleanup.sh" "system_cleanup.sh called" "$CALL_LOG"
check_grep "monthly calls editor_cleanup.sh" "editor_cleanup.sh called" "$CALL_LOG"
check_grep "monthly calls deep_cleaner.sh" "deep_cleaner.sh called" "$CALL_LOG"

# ---- Test 8: weekly matrix continues after a sub-script failure and exits non-zero ----
make_mock_fail "node_maintenance.sh"
: >"$CALL_LOG"
t8_exit=0
bash "$MOCK_DIR/run_all_maintenance.sh" weekly >"$TEST_DIR/t8.log" 2>&1 || t8_exit=$?
if [[ $t8_exit -ne 0 ]]; then
	echo "PASS: weekly mode exits non-zero when a sub-script fails"
	PASS=$((PASS + 1))
else
	echo "FAIL: weekly mode should exit non-zero on sub-script failure"
	FAIL=$((FAIL + 1))
fi
check_grep "weekly continues after node failure" "node_maintenance.sh called (fail)" "$CALL_LOG"
check_grep "weekly still runs google_drive_monitor after failure" "google_drive_monitor.sh called" "$CALL_LOG"
check_grep "weekly still runs service_optimizer after failure" "service_optimizer.sh called" "$CALL_LOG"
check_grep "weekly still runs performance_optimizer after failure" "performance_optimizer.sh called" "$CALL_LOG"
make_mock_ok "node_maintenance.sh"

# ---- Test 9: missing sub-script is recorded and the matrix exits non-zero ----
rm -f "$MOCK_DIR/performance_optimizer.sh"
: >"$CALL_LOG"
t9_exit=0
bash "$MOCK_DIR/run_all_maintenance.sh" weekly >"$TEST_DIR/t9.log" 2>&1 || t9_exit=$?
if [[ $t9_exit -ne 0 ]]; then
	echo "PASS: weekly mode exits non-zero when a sub-script is missing"
	PASS=$((PASS + 1))
else
	echo "FAIL: weekly mode should exit non-zero when a sub-script is missing"
	FAIL=$((FAIL + 1))
fi
check_grep "missing performance_optimizer noted" "performance_optimizer.sh not found/executable" "$TEST_DIR/t9.log"
check_grep "weekly still runs service_optimizer when performance is missing" "service_optimizer.sh called" "$CALL_LOG"
make_mock_ok "performance_optimizer.sh"

# ---- Test 10: master log file is created in LOG_DIR ----
# Remove any master logs left by earlier tests so this assertion is unambiguous.
rm -f "$LOG_TMP"/maintenance_master_*.log 2>/dev/null || true
: >"$CALL_LOG"
bash "$MOCK_DIR/run_all_maintenance.sh" health >"$TEST_DIR/t10.log" 2>&1
log_count=$(find "$LOG_TMP" -name "maintenance_master_*.log" -type f 2>/dev/null | wc -l | tr -d ' ')
if [[ $log_count -gt 0 ]]; then
	echo "PASS: master log file created in LOG_DIR"
	PASS=$((PASS + 1))
else
	echo "FAIL: master log file not found under $LOG_TMP"
	FAIL=$((FAIL + 1))
fi

# ---- Test 11: concurrent locking prevents second instance ----
# Pre-create a fresh lock so the orchestrator sees a recent (non-stale) lock
mkdir -p "$LOG_TMP/run_all_maintenance.lock"
: >"$CALL_LOG"
t11_out=$(bash "$MOCK_DIR/run_all_maintenance.sh" health 2>&1 || true)
rmdir "$LOG_TMP/run_all_maintenance.lock" 2>/dev/null || true
if echo "$t11_out" | grep -q "already running"; then
	echo "PASS: concurrent lock blocks second instance"
	PASS=$((PASS + 1))
else
	echo "FAIL: expected 'already running' message; got: $t11_out"
	FAIL=$((FAIL + 1))
fi
if ! grep -q "health_check.sh called" "$CALL_LOG" 2>/dev/null; then
	echo "PASS: no sub-scripts called while locked"
	PASS=$((PASS + 1))
else
	echo "FAIL: sub-scripts were invoked despite active lock"
	FAIL=$((FAIL + 1))
fi

# ---- Test 12: idempotency — two sequential runs both dispatch successfully ----
: >"$CALL_LOG"
bash "$MOCK_DIR/run_all_maintenance.sh" health >"$TEST_DIR/t12a.log" 2>&1
bash "$MOCK_DIR/run_all_maintenance.sh" health >"$TEST_DIR/t12b.log" 2>&1
call_count=$(grep -c "health_check.sh called" "$CALL_LOG" 2>/dev/null || true)
if [[ $call_count -eq 2 ]]; then
	echo "PASS: idempotency — two sequential runs both dispatched"
	PASS=$((PASS + 1))
else
	echo "FAIL: expected 2 health_check.sh dispatches, got $call_count"
	FAIL=$((FAIL + 1))
fi

# ---- Test 13: parent-only TERM cancels jobs before releasing the lock ----
run_signal_test() {
	local mode="$1" task="$2"
	local signal_dir="$TEST_DIR/signal-$mode" parent attempt second_run="" rc=0
	mkdir -p "$signal_dir"
	cat >"$MOCK_DIR/$task" <<'MOCK'
#!/usr/bin/env bash
on_term() {
	# Wait for the test to attempt another run during cleanup.
	: >"$SIGNAL_DIR/cleaning"
	for ((attempt = 0; attempt < 30; attempt++)); do
		[[ -e $SIGNAL_DIR/allow-exit ]] && break
		sleep 0.05
	done
	if [[ -e $SIGNAL_DIR/allow-exit && -d $TEST_LOCK ]]; then
		: >"$SIGNAL_DIR/finished-cleanup"
	fi
	exit 0
}
trap on_term TERM
printf '%s\n' "$$" >"$SIGNAL_DIR/job.pid"
sleep 10
: >"$SIGNAL_DIR/completed-job"
MOCK
	chmod +x "$MOCK_DIR/$task"

	if [[ $mode == health ]]; then
		mv "$MOCK_DIR/$task" "$signal_dir/timed-probe"
		cp "$REPO_ROOT/maintenance/lib/foreground_timeout.sh" "$signal_dir/"
		cat >"$MOCK_DIR/$task" <<'MOCK'
#!/bin/bash
source "$SIGNAL_DIR/foreground_timeout.sh"
maintenance_foreground_timeout 15 "$SIGNAL_DIR/timed-probe"
MOCK
		chmod +x "$MOCK_DIR/$task"
	fi

	SIGNAL_DIR="$signal_dir" TEST_LOCK="$LOG_TMP/run_all_maintenance.lock" \
		bash "$MOCK_DIR/run_all_maintenance.sh" "$mode" >"$signal_dir/parent.log" 2>&1 &
	parent=$!
	for ((attempt = 0; attempt < 50; attempt++)); do
		[[ -s $signal_dir/job.pid ]] && break
		sleep 0.1
	done
	# Signal only the orchestrator PID, not its process group.
	kill -TERM "$parent" 2>/dev/null || true
	for ((attempt = 0; attempt < 20; attempt++)); do
		[[ -e $signal_dir/cleaning ]] && break
		sleep 0.05
	done
	if [[ -e $signal_dir/cleaning ]]; then
		second_run=$(bash "$MOCK_DIR/run_all_maintenance.sh" health 2>&1 || true)
	fi
	: >"$signal_dir/allow-exit"
	wait "$parent" || rc=$?

	if [[ $rc -eq 143 && $second_run == *"already running"* &&
		-f $signal_dir/finished-cleanup &&
		! -e $signal_dir/completed-job && ! -d $LOG_TMP/run_all_maintenance.lock ]]; then
		echo "PASS: parent-only TERM stopped $mode work before unlocking"
		PASS=$((PASS + 1))
	else
		echo "FAIL: parent-only TERM did not stop $mode work while locked (status $rc)"
		cat "$signal_dir/parent.log"
		FAIL=$((FAIL + 1))
		# Stop only the fixture if testing a regression leaves it running.
		if [[ -s $signal_dir/job.pid ]]; then
			kill -TERM "$(cat "$signal_dir/job.pid")" 2>/dev/null || true
		fi
	fi
}
run_signal_test quick quick_cleanup.sh
run_signal_test monthly system_cleanup.sh

# Run the same cancellation test through a real GNU timeout when available.
# shellcheck source=maintenance/lib/foreground_timeout.sh
source "$REPO_ROOT/maintenance/lib/foreground_timeout.sh"
if maintenance_foreground_timeout_command >/dev/null; then
	run_signal_test health health_check.sh
fi

# Compare one fast task and a deliberately slow scheduler.
make_mock_ok health_check.sh
cat >"$MOCK_DIR/smart_scheduler.sh" <<'MOCK'
#!/bin/bash
sleep 2
MOCK
chmod +x "$MOCK_DIR/smart_scheduler.sh"
bash "$MOCK_DIR/run_all_maintenance.sh" health >"$TEST_DIR/timing.log" 2>&1
check_grep "execution time excludes scheduler delay" "health_check.sh completed in [01]s" "$TEST_DIR/timing.log"

# Test the wait helper's return value directly; callers log each task separately.
sed -n '/^wait_for_pids() {/,/^}/p' "$SCRIPT" >"$TEST_DIR/wait_for_pids.sh"
rc=0
CI=true bash -c '
	source "$1"
	(exit 7) &
	first=$!
	(exit 9) &
	second=$!
	wait_for_pids test "$first" "$second"
' _ "$TEST_DIR/wait_for_pids.sh" || rc=$?
if ((rc == 7)); then
	echo "PASS: wait_for_pids returns the first failure status"
	PASS=$((PASS + 1))
else
	echo "FAIL: wait_for_pids returned $rc instead of 7"
	FAIL=$((FAIL + 1))
fi

# ---- Summary ----
echo ""
echo "=== Results: $PASS passed, $FAIL failed ==="
[[ $FAIL -eq 0 ]]
