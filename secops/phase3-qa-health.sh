#!/usr/bin/env bash
# ==============================================================================
# PHASE 3: QA, HEALTH CHECK, & DRIFT DETECTION
# ==============================================================================
# Part of SecOps Autopilot
# Cadence: Daily (8:00 AM)
# ==============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=secops/lib/ai_engine.sh
source "$SCRIPT_DIR/lib/ai_engine.sh"

DEV_ROOT="$HOME/dev"
REPOS=(
	"personal-config"
	"ctrld-sync"
	"email-security-pipeline"
	"Seatek_Analysis"
	"Hydrograph_Versus_Seatek_Sensors_Project"
	"series_correction_project_updated"
)
LOG_FILE="$HOME/.qa-health-history.log"
SSH_ROTATION_PLIST="$HOME/Library/LaunchAgents/com.speedybee.sshkeyrotation.plist"
SSH_ROTATION_LABEL="com.speedybee.sshkeyrotation"

# Per-repo test wall-clock cap (seconds) so a hung suite can't wedge the daemon.
: "${SECOPS_TEST_TIMEOUT:=600}"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >>"$LOG_FILE"; }

# SECURITY: Use mktemp -d to prevent CWE-377 insecure predictable temporary file symlink attacks.
MAIN_PID=$$
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/phase3_qa.XXXXXX")"
cleanup() {
	if [ "$$" -eq "$MAIN_PID" ]; then
		rm -rf "$TMP_DIR"
	fi
}
trap cleanup EXIT INT TERM

notify() {
	local msg="$1"
	osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' -- "$msg" "SecOps Autopilot" 2>/dev/null || true
}

# Decide and run the repo's OWN declared test command.
# Returns: 0 pass, 1 fail, 2 no-test-path (skip — not a failure).
run_project_tests() {
	local dir="$1"
	# Run in a subshell so the `cd` is scoped and can't leak the main
	# process's cwd to the next repo iteration. `exit` codes from the
	# subshell are naturally propagated as this function's return code.
	(
		cd "$dir"

		# 1) Makefile is the strongest signal of the repo's real convention.
		if [ -f "Makefile" ]; then
			if grep -qE '^test-all:' Makefile; then
				run_timeout "$SECOPS_TEST_TIMEOUT" make test-all 2>&1
				exit $?
			elif grep -qE '^test:' Makefile; then
				run_timeout "$SECOPS_TEST_TIMEOUT" make test 2>&1
				exit $?
			fi
		fi

		# 2) Node project — only if a real "test" script is declared.
		if [ -f "package.json" ]; then
			if node -e 'process.exit((require("./package.json").scripts||{}).test?0:1)' 2>/dev/null; then
				run_timeout "$SECOPS_TEST_TIMEOUT" npm run test -- --watchAll=false 2>&1
				exit $?
			else
				echo "package.json present but no 'test' script declared — skipping."
				exit 2
			fi
		fi

		# 3) Python project — prefer the repo's own venv, then a pytest on PATH.
		if [ -f "pyproject.toml" ] || [ -f "requirements.txt" ] || [ -f "pytest.ini" ]; then
			if [ -x ".venv/bin/pytest" ]; then
				run_timeout "$SECOPS_TEST_TIMEOUT" .venv/bin/pytest 2>&1
				exit $?
			elif command -v pytest &>/dev/null; then
				run_timeout "$SECOPS_TEST_TIMEOUT" pytest 2>&1
				exit $?
			else
				echo "Python project but no .venv/pytest available — skipping."
				exit 2
			fi
		fi

		echo "no recognized test path, skipping."
		exit 2
	)
}

audit_system_drift() {
	echo "Auditing system configuration drift..."
	local dns_failed=0

	if command -v scutil &>/dev/null; then
		echo "DNS configuration:"
		scutil --dns | grep -A 5 "nameserver" || true

		# scutil's "reach" field reports 0x0 (Not Reachable) for 127.0.0.1 resolvers
		# even when resolution works, which is normal under Control D / VPN capture.
		# Judge DNS by whether names actually resolve, not by the reachability flag.
		if command -v dscacheutil &>/dev/null; then
			if dscacheutil -q host -a name github.com 2>/dev/null | grep -q ip_address; then
				echo "DNS resolution: OK (github.com resolved; ignoring scutil reach flags)."
			else
				echo "DNS resolution: FAILED (github.com did not resolve)."
				dns_failed=1
			fi
		fi
	fi

	if [ -f "$DEV_ROOT/personal-config/scripts/verify_ssh_config.sh" ]; then
		echo "SSH Config Status:"
		bash "$DEV_ROOT/personal-config/scripts/verify_ssh_config.sh" || true
	fi

	# SSH key rotation is not implemented. com.speedybee.vibe-rotate.plist rotates
	# desktop borders themes, not SSH keys, so pointing this check at it would be a
	# false positive. Only report when a real rotation agent is actually installed.
	if [ -f "$SSH_ROTATION_PLIST" ]; then
		if launchctl list | grep -q "$SSH_ROTATION_LABEL"; then
			echo "SSH key rotation LaunchAgent: active."
		else
			echo "SSH key rotation LaunchAgent: present but inactive."
		fi
	else
		echo "SSH key rotation LaunchAgent: not configured (no rotation agent installed; check skipped)."
	fi

	# Surface DNS failure to the caller so it can gate the phase exit status.
	return "$dns_failed"
}

echo "Starting Phase 3: QA & Drift Audit..."
log "START - Phase 3 run begin."
overall=0

# --- Per-repo build/test verification ---
for repo in "${REPOS[@]}"; do
	dir="$DEV_ROOT/$repo"
	if [ ! -d "$dir/.git" ]; then
		echo "skip: $repo (not a git repo)"
		log "SKIP - $repo not a git repo."
		continue
	fi

	echo "==> testing $repo"
	set +e
	repo_log="$TMP_DIR/test_run_${repo}.log"
	run_project_tests "$dir" >"$repo_log" 2>&1
	rc=$?
	set -e

	case "$rc" in
	0)
		echo "  $repo: passed."
		log "PASS - $repo."
		;;
	2)
		echo "  $repo: no test path, skipped."
		log "SKIP - $repo no test path."
		;;
	124)
		echo "  $repo: tests TIMED OUT (>${SECOPS_TEST_TIMEOUT}s)."
		notify "QA timeout in ${repo}."
		log "TIMEOUT - $repo exceeded ${SECOPS_TEST_TIMEOUT}s."
		overall=1
		;;
	*)
		echo "  tests FAILED for $repo (rc=$rc), requesting diagnostics..."
		ai_diagnose "Analyze this test failure log, identify the root cause, and provide a concise step-by-step fix following Security-First Development guidelines. Be brief." \
			<"$repo_log" || true
		notify "QA failed in ${repo}. Diagnostics generated."
		log "FAIL - $repo test regression (rc=$rc)."
		overall=1
		;;
	esac
done

# --- System-level Drift Audit ---
# Capture the status without tripping `set -e`: a bare failing call would abort the
# script here, before drift_rc is assigned, losing the audit output and the report.
# SECURITY: write under the mktemp -d run dir (CWE-377), not a predictable /tmp path.
drift_log="$TMP_DIR/drift_audit.log"
drift_rc=0
audit_system_drift >"$drift_log" 2>&1 || drift_rc=$?
echo "Drift audit summary:"
ai_diagnose "Review this system configuration log. Are there signs of configuration drift, inactive launch daemons, or DNS leaks? Respond with 'No drift detected' or a short warning list. Do not suggest applying changes automatically. Be brief." \
	<"$drift_log" || true

# A DNS resolution failure is a real health problem, so it must affect the exit
# status rather than only appearing in the printed report.
if [ "$drift_rc" -ne 0 ]; then
	echo "Drift audit reported a DNS resolution failure."
	log "FAIL - DNS resolution failed during drift audit."
	overall=1
fi

if [ "$overall" -eq 0 ]; then
	echo "Phase 3 complete. System healthy and aligned."
	log "SUCCESS - All checks passed or skipped."
else
	echo "Phase 3 complete with failures. See $LOG_FILE."
	log "PARTIAL - One or more repos failed."
fi

exit "$overall"
