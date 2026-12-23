#!/usr/bin/env bash
# Run one GitNexus remote sync cycle and stop only after completion is published.
set -euo pipefail

PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PATH
GITNEXUS_BIN="${GITNEXUS_BIN:-/opt/homebrew/bin/gitnexus}"
GITNEXUS_HOME="${GITNEXUS_HOME:-$HOME/.gitnexus}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
WATCH_CONFIG="$GITNEXUS_HOME/watch_config.yml"
WATCH_DIR="$GITNEXUS_HOME/watch"
RUN_POINTER="$WATCH_DIR/maintenance-one-cycle.log-path"
STATE_FILE="$WATCH_DIR/auto-sync-state.json"
MAX_WAIT_SECONDS="${GITNEXUS_AUTO_SYNC_MAX_WAIT_SECONDS:-21600}"
POLL_SECONDS="${GITNEXUS_AUTO_SYNC_POLL_SECONDS:-5}"
# Same-day retries after a skipped scheduled run (local HHMM), tried in order.
# Each retry is a full scheduled run: it still needs working SSH authentication.
RETRY_TIMES="${GITNEXUS_AUTO_SYNC_RETRY_TIMES:-1400 1600}"
# Per-day ledger of scheduled-run outcomes, so a retry only fires when the day
# still needs one and the review can tell why a run was skipped.
RUN_LEDGER="$WATCH_DIR/auto-sync-runs-$(date +%Y%m%d).json"
MANUAL=0
FORCE_TARGET_EMBEDDINGS=0

for arg in "$@"; do
	case "$arg" in
	--manual) MANUAL=1 ;;
	--force-target-embeddings) FORCE_TARGET_EMBEDDINGS=1 ;;
	*)
		printf "Usage: %s [--manual] [--force-target-embeddings]\n" "$0" >&2
		exit 64
		;;
	esac
done

mkdir -p "$LOG_DIR" "$WATCH_DIR"
RUN_ID="$(date "+%Y%m%d-%H%M%S")-$$"
LOG_FILE="$LOG_DIR/gitnexus-auto-sync-$RUN_ID.log"
START_EPOCH="$(date "+%s")"
FINISHED=0

log() {
	printf "[%s] %s\n" "$(date "+%Y-%m-%dT%H:%M:%S%z")" "$*" | tee -a "$LOG_FILE"
}
on_exit() {
	local rc=$?
	if [[ $FINISHED -eq 0 ]]; then
		log "End time: $(date "+%Y-%m-%dT%H:%M:%S%z"); wrapper_exit=$rc"
	fi
}
trap on_exit EXIT
log "Start time: $(date "+%Y-%m-%dT%H:%M:%S%z"); mode=$([[ $MANUAL -eq 1 ]] && printf manual || printf scheduled)"

check_ssh_auth() {
	# Pin the 1Password socket: launchd hands us the stock Apple agent, and
	# ssh-add does not read IdentityAgent from ~/.ssh/config. Use one agent
	# option and do not reuse a master connection for this signed probe.
	local out
	out="$(timeout "$SSH_PROBE_TIMEOUT" ssh -T -S none -o BatchMode=yes -o ConnectTimeout=5 -o "IdentityAgent=$GITNEXUS_OP_SSH_SOCK" git@github.com 2>&1 || true)"
	if [[ $out == *"You've successfully authenticated"* ]]; then
		return 0
	fi
	log "SSH probe failed: ${out:-<no output>}"
	return 1
}

# Bounded wait for SSH authentication.
# The 1Password SSH agent may be locked or awaiting biometric approval when launchd
# fires. Rather than skipping the whole day, wait for a grace window and post one
# notification so authorization can happen without watching the clock.
SSH_WAIT_SECONDS="${GITNEXUS_AUTO_SYNC_SSH_WAIT_SECONDS:-3600}"
SSH_RETRY_SECONDS="${GITNEXUS_AUTO_SYNC_SSH_RETRY_SECONDS:-300}"
# Whole signed probe, including Touch ID. ConnectTimeout remains 5 seconds.
SSH_PROBE_TIMEOUT="${GITNEXUS_SSH_PROBE_TIMEOUT:-60}"
if [[ ! $SSH_PROBE_TIMEOUT =~ ^[1-9][0-9]{0,2}$ ]] || ((SSH_PROBE_TIMEOUT > 120)); then
	log "ERROR: GITNEXUS_SSH_PROBE_TIMEOUT must be a whole number of seconds from 1 to 120."
	exit 64
fi
GITNEXUS_OP_SSH_SOCK="$HOME/.ssh/1password-agent.sock"

# Identity listing never asks for a signature, so poll it first. Only spend
# a real signed probe when 1Password actually has keys loaded.
ssh_agent_has_keys() {
	[[ -S $GITNEXUS_OP_SSH_SOCK ]] || return 1
	timeout 5 env SSH_AUTH_SOCK="$GITNEXUS_OP_SSH_SOCK" ssh-add -l >/dev/null 2>&1
}

notify() {
	/usr/bin/osascript -e "display notification \"$1\" with title \"GitNexus auto-sync\"" >/dev/null 2>&1 || true
}

notify_ssh_wait() {
	notify "Approve the 1Password prompt to let the GitNexus cycle run."
}

# Append one outcome to today's ledger. Written atomically so a concurrent
# reader never sees a half-written file.
ledger_write() {
	# $1 = outcome, $2 = detail
	python3 - "$RUN_LEDGER" "$1" "$2" "$LOG_FILE" <<'PY'
import datetime
import json
import os
import pathlib
import sys
path = pathlib.Path(sys.argv[1])
try:
    runs = json.loads(path.read_text())
except (OSError, json.JSONDecodeError):
    runs = []
if not isinstance(runs, list):
    runs = []
runs.append({
    "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    "outcome": sys.argv[2],
    "detail": sys.argv[3],
    "log": os.path.basename(sys.argv[4]),
})
tmp = path.with_name(path.name + ".tmp")
tmp.write_text(json.dumps(runs, indent=2) + "\n")
os.replace(tmp, path)
PY
}

# True when today's ledger already holds a cycle that ran to completion with
# every repository ANALYZED or SKIPPED. Only then are further retries unnecessary.
ledger_day_satisfied() {
	python3 - "$RUN_LEDGER" <<'PY'
import json
import pathlib
import sys
try:
    runs = json.loads(pathlib.Path(sys.argv[1]).read_text())
except (OSError, json.JSONDecodeError):
    raise SystemExit(1)
ok = any(r.get("outcome") == "cycle-complete" for r in runs if isinstance(r, dict))
raise SystemExit(0 if ok else 1)
PY
}

ledger_has_outcome() {
	python3 - "$RUN_LEDGER" "$1" <<'PY'
import json
import pathlib
import sys
try:
    runs = json.loads(pathlib.Path(sys.argv[1]).read_text())
except (OSError, json.JSONDecodeError):
    raise SystemExit(1)
raise SystemExit(0 if any(r.get("outcome") == sys.argv[2] for r in runs) else 1)
PY
}

wait_for_ssh_auth() {
	local deadline attempt notified
	deadline=$(($(date "+%s") + SSH_WAIT_SECONDS))
	attempt=0
	notified=0
	while :; do
		if ! ssh_agent_has_keys; then
			log "SSH agent has no identities yet (1Password locked?); waiting without prompting."
			sleep "$SSH_RETRY_SECONDS"
			(($(date "+%s") >= deadline)) && return 1
			continue
		fi
		attempt=$((attempt + 1))
		if check_ssh_auth; then
			if ((attempt > 1)); then
				log "SSH authentication became available after ${attempt} attempt(s); proceeding."
			fi
			return 0
		fi
		if (($(date "+%s") >= deadline)); then
			return 1
		fi
		if ((notified == 0)); then
			log "SSH authentication unavailable; waiting up to ${SSH_WAIT_SECONDS}s (retry every ${SSH_RETRY_SECONDS}s) for 1Password authorization."
			notify_ssh_wait
			notified=1
		fi
		sleep "$SSH_RETRY_SECONDS"
	done
}

ssh_ready=0
if [[ $MANUAL -eq 0 ]]; then
	scheduled_window="$(date "+%H%M")"
	# launchd can coalesce or delay slots. Check the ledger for *every*
	# non-manual invocation before either listing keys or probing GitHub.
	if ledger_day_satisfied; then
		log "SKIPPED: scheduled start $scheduled_window; a cycle already completed today."
		FINISHED=1
		log "End time: $(date "+%Y-%m-%dT%H:%M:%S%z"); wrapper_exit=0"
		exit 0
	fi
	if [[ " ${RETRY_TIMES} " == *" $scheduled_window "* ]]; then
		log "Retry slot $scheduled_window: no completed cycle today; proceeding."
	elif ((10#$scheduled_window < 1230 || 10#$scheduled_window > 1234)); then
		# Preserve authenticated wake catch-up, with bounded waiting only in
		# the original afternoon grace window.
		if ((10#$scheduled_window > 1234 && 10#$scheduled_window <= 1400)); then
			if wait_for_ssh_auth; then ssh_ready=1; fi
		else
			if check_ssh_auth; then ssh_ready=1; fi
		fi
		if [[ $ssh_ready -eq 0 ]]; then
			log "SKIPPED: outside the 12:30-12:34 PM start window and SSH authentication is not active."
			ledger_write wake-guard-skip "outside start window and SSH not active"
			FINISHED=1
			log "End time: $(date "+%Y-%m-%dT%H:%M:%S%z"); wrapper_exit=0"
			exit 0
		fi
		log "Wake-triggered start: SSH authentication verified; proceeding with catch-up cycle."
	fi
fi

# Pre-flight check: verify SSH authentication to GitHub is ready.
# If the 1Password SSH agent is locked or awaiting biometric approval, wait for a
# bounded grace window (default 60 min) instead of skipping the whole day. This
# still avoids hanging for 9 minutes (60s x 9 repos) on a genuinely dead network,
# because the wait is capped and the cycle never starts without working auth.
if [[ $ssh_ready -eq 0 ]] && ! wait_for_ssh_auth; then
	if [[ $MANUAL -eq 1 ]]; then
		log "ERROR: SSH authentication to GitHub unavailable after ${SSH_WAIT_SECONDS}s (SSH agent locked, awaiting authorization, or network offline)."
		exit 1
	else
		log "SKIPPED: SSH authentication to GitHub unavailable after ${SSH_WAIT_SECONDS}s (SSH agent locked, awaiting authorization, or network offline)."
		ledger_write ssh-unavailable-skip "SSH authentication unavailable after ${SSH_WAIT_SECONDS}s"
		FINISHED=1
		log "End time: $(date "+%Y-%m-%dT%H:%M:%S%z"); wrapper_exit=0"
		exit 0
	fi
fi

[[ -x $GITNEXUS_BIN ]] || {
	log "ERROR: missing GitNexus executable: $GITNEXUS_BIN"
	exit 1
}
# GitNexus needs a platform-native database module. A reinstall or upgrade can
# leave it missing, and every command then fails with ERR_DLOPEN_FAILED.
# Detect that before the cycle and notify, since a silent log line is easy to miss.
if ! "$GITNEXUS_BIN" auto-sync status >/dev/null 2>&1; then
	status_probe="$("$GITNEXUS_BIN" auto-sync status 2>&1 || true)"
	if [[ $status_probe == *"ERR_DLOPEN_FAILED"* ]]; then
		log "ERROR: GitNexus native module is missing (ERR_DLOPEN_FAILED); reinstall or rebuild gitnexus before the next cycle."
		notify "GitNexus cannot start: its native database module is missing. Reinstall gitnexus."
		[[ $MANUAL -eq 1 ]] || ledger_write native-module-missing "ERR_DLOPEN_FAILED from gitnexus auto-sync status"
		exit 1
	fi
fi
[[ -r $WATCH_CONFIG ]] || {
	log "ERROR: unreadable watcher config: $WATCH_CONFIG"
	exit 1
}
grep -Eq "^max_concurrency:[[:space:]]*1[[:space:]]*$" "$WATCH_CONFIG" || {
	log "ERROR: max_concurrency must remain 1."
	exit 1
}
grep -Eq "^sync_interval_minutes:[[:space:]]*35791[[:space:]]*$" "$WATCH_CONFIG" || {
	log "ERROR: sync_interval_minutes must remain 35791 to prevent a follow-up cycle."
	exit 1
}
if grep -Eiq "repoprompt|repo-prompt" "$WATCH_CONFIG"; then
	log "ERROR: RepoPrompt appears in config; refusing to run."
	exit 1
fi

CLONE_ROOT="$HOME/dev/.gitnexus-auto-sync/github.com/abhimehro"
python3 - "$CLONE_ROOT" <<"PY"
import json
import pathlib
import sys
root = pathlib.Path(sys.argv[1])
for name in ("personal-config", "ctrld-sync", "Seatek_Analysis"):
    path = root / name / ".gitnexusrc"
    if not path.exists():
        # Fresh depth-1 clone whose HEAD predates the tracked .gitnexusrc:
        # checkout would materialize it, so the stranded untracked copy is
        # gone. Use the version tracked on origin/main instead of failing.
        import subprocess
        r = subprocess.run(["git", "-C", str(root / name), "show", "origin/main:.gitnexusrc"], capture_output=True, text=True)
        if r.returncode == 0:
            try:
                if json.loads(r.stdout).get("embeddings") is True:
                    print(f"Embeddings policy verified (tracked): {name}=true")
                    continue
            except json.JSONDecodeError:
                pass
    try:
        config = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"ERROR: invalid or missing {path}: {exc}")
    if config.get("embeddings") is not True:
        raise SystemExit(f"ERROR: embeddings must be true in {path}")
    print(f"Embeddings policy verified: {name}=true")
PY

status_output="$("$GITNEXUS_BIN" auto-sync status 2>&1)" || {
	log "ERROR: cannot read watcher status: $status_output"
	exit 1
}
state="$(printf "%s\n" "$status_output" | awk -F= '/^state=/ {split($2, fields, " "); print fields[1]; exit}')"
if [[ $state == "stale" ]]; then
	stale_pid="$(printf "%s\n" "$status_output" | sed -n 's/.*[[:space:]]pid=\([0-9][0-9]*\).*/\1/p' | head -n 1)"
	if [[ -z $stale_pid && -r "$WATCH_DIR/watch.pid" ]]; then
		stale_pid="$(tr -d '[:space:]' <"$WATCH_DIR/watch.pid" 2>/dev/null || true)"
	fi
	pid_alive=0
	if [[ $stale_pid =~ ^[0-9]+$ ]] && kill -0 "$stale_pid" 2>/dev/null; then
		stale_cmd="$(ps -p "$stale_pid" -o command= 2>/dev/null || true)"
		if [[ $stale_cmd == *gitnexus* && $stale_cmd == *auto-sync* ]]; then
			pid_alive=1
		else
			log "Saved stale pid=$stale_pid now belongs to an unrelated process (${stale_cmd:-unknown}); treating watcher as dead."
		fi
	fi
	live_watcher=0
	if [[ ${GITNEXUS_SKIP_PGREP_CHECK:-0} != "1" ]] && pgrep -f "gitnexus([[:space:]]|$).*auto-sync([[:space:]]+start|$)" >/dev/null 2>&1; then
		live_watcher=1
	fi
	if [[ $pid_alive -eq 1 || $live_watcher -eq 1 ]]; then
		log "ERROR: watcher state is stale but a GitNexus auto-sync process is still alive (pid=${stale_pid:-unknown}); refusing forced cleanup."
		notify "GitNexus auto-sync refused stale cleanup: watcher still running (pid=${stale_pid:-unknown})."
		[[ $MANUAL -eq 1 ]] || ledger_write stale-refused-alive "watcher process still alive (pid=${stale_pid:-unknown})"
		exit 1
	fi
	log "Recovering stale watcher state (verified dead pid=${stale_pid:-none})."
	"$GITNEXUS_BIN" auto-sync stop >>"$LOG_FILE" 2>&1 || true
	status_output="$("$GITNEXUS_BIN" auto-sync status 2>&1 || true)"
	state="$(printf "%s\n" "$status_output" | awk -F= '/^state=/ {split($2, fields, " "); print fields[1]; exit}')"
	if [[ $state == "stale" ]]; then
		stale_backup_dir="$WATCH_DIR/stale-backup.$RUN_ID"
		mkdir -p "$stale_backup_dir"
		for runtime_file in watch.pid watch.mutex watch.owner.json watch.status.json; do
			if [[ -e "$WATCH_DIR/$runtime_file" ]]; then
				mv -f "$WATCH_DIR/$runtime_file" "$stale_backup_dir/$runtime_file"
			fi
		done
		rm -f "$RUN_POINTER"
		log "Archived dead watcher runtime files to $stale_backup_dir"
		status_output="$("$GITNEXUS_BIN" auto-sync status 2>&1)" || {
			log "ERROR: cannot read watcher status after stale cleanup: $status_output"
			exit 1
		}
		state="$(printf "%s\n" "$status_output" | awk -F= '/^state=/ {split($2, fields, " "); print fields[1]; exit}')"
	fi
fi
if [[ $state == "running" ]]; then
	prior_log=""
	if [[ -r $RUN_POINTER ]]; then prior_log="$(cat "$RUN_POINTER")"; fi
	if [[ -n $prior_log && -f $prior_log ]] && grep -Fq "[auto-sync] Watch loop finished:" "$prior_log"; then
		log "Prior cycle completed; requesting clean shutdown. Log: $prior_log"
		"$GITNEXUS_BIN" auto-sync stop >>"$LOG_FILE" 2>&1 || {
			log "ERROR: clean recovery stop failed; watcher left untouched."
			exit 1
		}
		rm -f "$RUN_POINTER"
		printf "[%s] Recovery: stopped after completion.\n" "$(date "+%Y-%m-%dT%H:%M:%S%z")" >>"$prior_log"
		FINISHED=1
		log "End time: $(date "+%Y-%m-%dT%H:%M:%S%z"); recovered_previous_run=true"
		exit 0
	fi
	log "ERROR: watcher already running; not starting another cycle or stopping it."
	exit 1
fi
[[ $state == "stopped" ]] || {
	log "ERROR: watcher state is $state, not stopped; refusing to clear state or start."
	exit 1
}

# Preserve a stranded .gitnexusrc only after the watcher reports stopped.
# The helper never cleans or restores overlay files.
CLONE_REPAIR_SCRIPT="${MAINTENANCE_HOME:-$HOME/Library/Maintenance}/bin/gitnexus_clone_repair.sh"
if [[ -x $CLONE_REPAIR_SCRIPT ]]; then
	"$CLONE_REPAIR_SCRIPT" "$CLONE_ROOT"/*/ 2>/dev/null | while IFS= read -r line; do log "$line"; done
fi

if [[ $FORCE_TARGET_EMBEDDINGS -eq 1 ]]; then
	backup="$STATE_FILE.pre-embedding-rebuild-$RUN_ID.bak"
	python3 - "$STATE_FILE" "$backup" "$CLONE_ROOT" <<"PY"
import json
import os
import pathlib
import shutil
import sys
state_path = pathlib.Path(sys.argv[1])
backup_path = pathlib.Path(sys.argv[2])
root = pathlib.Path(sys.argv[3])
data = json.loads(state_path.read_text())
expected = [root / name for name in ("personal-config", "ctrld-sync", "Seatek_Analysis")]
for repo in expected:
    key = str(repo.resolve()) + "|main"
    if key not in data or not isinstance(data[key], dict):
        raise SystemExit(f"Missing valid auto-sync state entry: {key}")
    if not isinstance(data[key].get("analyzedCommitId"), str):
        raise SystemExit(f"Unexpected analyzedCommitId value for {key}")
shutil.copy2(state_path, backup_path)
for repo in expected:
    key = str(repo.resolve()) + "|main"
    data[key]["analyzedCommitId"] = ""
    data[key]["lastAnalyzeStatus"] = "skipped"
tmp = state_path.with_name(state_path.name + ".tmp.force-embeddings")
tmp.write_text(json.dumps(data, indent=2) + "\n")
os.replace(tmp, state_path)
print("Forced analysis for: personal-config, ctrld-sync, Seatek_Analysis")
print(f"Pre-change auto-sync state backup: {backup_path}")
PY
	log "One-time force enabled for the three embeddings-selected indexes; all other repo state remains unchanged."
fi

pointer_tmp="$RUN_POINTER.tmp.$$"
printf "%s\n" "$LOG_FILE" >"$pointer_tmp"
mv -f "$pointer_tmp" "$RUN_POINTER"
log "Starting one auto-sync cycle with reduced CPU priority (nice 10)."
nice -n 10 "$GITNEXUS_BIN" auto-sync start >>"$LOG_FILE" 2>&1 &
watch_cli_pid=$!

while ! grep -Fq "[auto-sync] Watch loop finished:" "$LOG_FILE"; do
	if ! kill -0 "$watch_cli_pid" 2>/dev/null; then
		wait "$watch_cli_pid" || true
		log "ERROR: GitNexus exited before publishing its completion signal; no forced cleanup attempted."
		exit 1
	fi
	elapsed=$(($(date "+%s") - START_EPOCH))
	if ((elapsed >= MAX_WAIT_SECONDS)); then
		FINISHED=1
		log "TIMEOUT: no completion after ${MAX_WAIT_SECONDS}s. Exiting without stopping or killing the active watcher/analyzer; review this run manually."
		log "End time: $(date "+%Y-%m-%dT%H:%M:%S%z"); wrapper_exit=75; watcher_left_running=true"
		exit 75
	fi
	sleep "$POLL_SECONDS"
done

log "Completion signal received; requesting graceful watcher stop."
"$GITNEXUS_BIN" auto-sync stop >>"$LOG_FILE" 2>&1 || {
	log "ERROR: stop command failed; no signal escalation attempted."
	exit 1
}
stopped=0
for _ in $(seq 1 30); do
	status_output="$("$GITNEXUS_BIN" auto-sync status 2>&1 || true)"
	state="$(printf "%s\n" "$status_output" | awk -F= '/^state=/ {split($2, fields, " "); print fields[1]; exit}')"
	if [[ $state == "stopped" ]]; then
		stopped=1
		break
	fi
	sleep 1
done
[[ $stopped -eq 1 ]] || {
	log "ERROR: watcher did not report stopped; leaving it untouched."
	exit 1
}
wait "$watch_cli_pid" || {
	log "ERROR: watcher stopped but CLI returned non-zero."
	exit 1
}

python3 - "$GITNEXUS_HOME/watch/project_commit_info.txt" <<"PY" | tee -a "$LOG_FILE"
import pathlib
import sys
path = pathlib.Path(sys.argv[1])
if not path.is_file():
    print("Repository outcomes unavailable: result file missing.")
    raise SystemExit
remote = None
for line in path.read_text(errors="replace").splitlines():
    if line.startswith("remote: "):
        remote = line.partition(": ")[2].strip()
    elif line.startswith("status: ") and remote:
        name = remote.rsplit("/", 1)[-1].removesuffix(".git")
        status = line.partition(": ")[2].strip()
        label = {"success": "ANALYZED", "skipped": "SKIPPED", "failed": "FAILED", "threshold_skipped": "THRESHOLD_SKIPPED"}.get(status, status.upper())
        print(f"Repository outcome: {name}={label}")
        remote = None
PY

# Surface hard repo failures. LOG_FILE is unique per run (RUN_ID), so only this
# cycle's outcomes are counted. ANALYZED/SKIPPED are fine; anything else is not.
bad_repos="$(grep "^Repository outcome:" "$LOG_FILE" | grep -vE "=(ANALYZED|SKIPPED)$" | sed "s/^Repository outcome: //" | paste -sd, - || true)"
# Missing result file means outcomes are unknown, which must not look like success.
if grep -Fq "Repository outcomes unavailable" "$LOG_FILE"; then
	bad_repos="${bad_repos:+$bad_repos,}outcomes-unavailable"
fi

rm -f "$RUN_POINTER"
FINISHED=1
log "End time: $(date "+%Y-%m-%dT%H:%M:%S%z"); watcher_state=stopped"

if [[ -n $bad_repos ]]; then
	log "WARNING: repository failures this cycle: $bad_repos"
	[[ $MANUAL -eq 1 ]] || ledger_write cycle-failed "repository failures: $bad_repos"
	printf "gitnexus-auto-sync: repository failures: %s (log: %s)\n" "$bad_repos" "$LOG_FILE" >&2
	exit 3
fi
[[ $MANUAL -eq 1 ]] || ledger_write cycle-complete "all repository outcomes ANALYZED or SKIPPED"
