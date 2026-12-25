#!/opt/homebrew/bin/python3 -IB
"""One writer for macOS repository maintenance. Invoked by the adjacent launchers.

No daemon, automatic commits, workspace cleanup or automatic tool upgrades. The
scheduled indexer only fast-forwards explicitly configured, existing mirrors.
Exit 75 is a temporary hold, not a successful sync. A partial batch exits 3.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import selectors
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RC = "1.7.0-rc.1"
PATH = "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
MIRRORS = {
    "personal-config": "main",
    "ctrld-sync": "main",
    "abhimehro": "main",
    "email-security-pipeline": "main",
    "Seatek_Analysis": "main",
    "Hydrograph_Versus_Seatek_Sensors_Project": "main",
    "series_correction_project_updated": "main",
    "skill-execution-monitor": "main",
    "github-stats-extended": "master",
}
VECTORS = {"personal-config", "ctrld-sync", "email-security-pipeline", "Seatek_Analysis"}
# Never log argv, graph results, remote URLs, SSH output or arbitrary tool errors.
SHELL_BINS = {"sh", "bash", "zsh", "fish", "dash", "ksh"}
READONLY_BINS = {
    "grep", "rg", "egrep", "fgrep", "ag", "sed", "awk", "cat", "head", "tail",
    "less", "more", "echo", "printf", "ps", "pgrep", "pkill", "man", "which",
}
WRAPPER_BINS = {"env", "nice", "nohup", "timeout", "time", "exec"}
NODE_BINS = {"node", "bun", "deno"}
CLEANER_BINS = {"mo", "mole", "cleanmymac", "cmm", "CleanMyMac_5_CLI"}
INFO_FLAGS = {"-h", "--help", "-V", "--version"}
BUSY_FILES = (
    "index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
    "rebase-apply", "rebase-merge", "sequencer",
)


def competitor_category(command):
    """Match direct competing executable + subcommand, never raw argv text."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    idx = 0
    while idx < len(tokens):
        base = Path(tokens[idx]).name
        if base in WRAPPER_BINS:
            idx += 1
            while idx < len(tokens) and (
                tokens[idx].startswith("-")
                or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tokens[idx])
                or (base == "nice" and tokens[idx].lstrip("+-").isdecimal())
                or (base == "timeout" and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", tokens[idx]))
            ):
                idx += 1
            continue
        break
    if idx >= len(tokens):
        return None
    argv = tokens[idx:]
    exe = Path(argv[0]).name
    args = argv[1:]
    if exe in SHELL_BINS or exe in READONLY_BINS:
        return None
    if any(a in INFO_FLAGS for a in args):
        return None
    sub = next((a for a in args if not a.startswith("-")), None)
    if exe == "gitnexus":
        if sub in {"analyze", "watch"}:
            return "gitnexus"
        if sub == "auto-sync" and any(a in {"start", "restart"} for a in args[args.index(sub) + 1 :]):
            return "gitnexus"
        if sub == "embeddings" and any(a == "sync" for a in args[args.index(sub) + 1 :]):
            return "gitnexus"
        return None
    if exe in NODE_BINS:
        script_idx = next((i for i, a in enumerate(args) if not a.startswith("-")), None)
        if script_idx is None:
            return None
        script = args[script_idx]
        if re.search(r"/analyze-worker\.[jt]s$", script):
            return "gitnexus"
        if script.endswith(("gitnexus/dist/cli/index.js", ".gitnexus/run.cjs")):
            rest = args[script_idx + 1 :]
            nsub = next((a for a in rest if not a.startswith("-")), None)
            if nsub in {"analyze", "watch"}:
                return "gitnexus"
            if nsub == "auto-sync" and any(a in {"start", "restart"} for a in rest[rest.index(nsub) + 1 :]):
                return "gitnexus"
            if nsub == "embeddings" and any(a == "sync" for a in rest[rest.index(nsub) + 1 :]):
                return "gitnexus"
        return None
    if exe == "trunk" and sub in {"check", "fmt", "upgrade"}:
        return "trunk"
    if exe == "xcodebuild":
        return "build"
    if exe in {"swift", "cargo"} and sub in {"build", "test"}:
        return "build"
    if exe in CLEANER_BINS and sub in {"clean", "purge"}:
        return "cleaner"
    if exe in {"pnpm", "pnpm.cjs"} and sub == "store":
        pos = [a for a in args if not a.startswith("-")]
        if len(pos) >= 2 and pos[1] == "prune":
            return "cleaner"
    return None


class Failure(Exception):
    """Safe, fixed diagnostics only. A single repository may need attention."""


class Hold(Failure):
    """Stop the whole batch. Never try the next repository under pressure."""


class SSHUnavailable(Hold):
    """1Password agent or GitHub SSH authentication is unavailable."""


class BatchTimeout(Hold):
    """Six-hour batch deadline reached; leave any active child running."""


def now():
    return dt.datetime.now().astimezone()


def private_file(path):
    fd = os.open(path, os.O_APPEND | os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        os.close(fd)
        raise Hold("unsafe lock or log file")
    return os.fdopen(fd, "a+", encoding="utf-8")


def system_read(*args):
    try:
        return subprocess.check_output(args, timeout=3, text=True, errors="replace",
                                       stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Hold("system telemetry unavailable") from exc


def telemetry():
    data = system_read("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level", "vm.swapusage")
    pressure, _, swap = data.partition("\n")
    used = re.search(r"\bused\s*=\s*([0-9.]+)M", swap)
    if not pressure.isdecimal() or not used:
        raise Hold("unknown memory pressure or swap format")
    return (int(pressure), os.getloadavg()[0] / (os.cpu_count() or 1),
            shutil.disk_usage(Path.home()).free / (1024 ** 3), float(used[1]))


def competing(group):
    # Raw commands bypass flock. Refuse an observed competing writer as well.
    listing = system_read("/bin/ps", "-axww", "-o", "pid=,pgid=,pcpu=,command=")
    cpu = 0.0
    observed = False
    self_pid = str(os.getpid())
    self_pgid = str(os.getpgrp())
    skip_pgids = {self_pgid}
    if group:
        skip_pgids.add(str(group))
    for line in listing.splitlines():
        fields = line.strip().split(None, 3)
        if len(fields) < 3:
            continue
        pid, pgid, pcpu = fields[0], fields[1], fields[2]
        try:
            cpu += float(pcpu)
        except ValueError as exc:
            raise Hold("CPU telemetry unavailable") from exc
        observed = True
        if len(fields) == 4 and pid != self_pid and pgid not in skip_pgids:
            category = competitor_category(fields[3])
            if category:
                return f"competing {category} process detected (pgid={pgid})"
    if not observed:
        raise Hold("CPU telemetry unavailable")
    if cpu / (os.cpu_count() or 1) >= 90:
        raise Hold("CPU utilization at or above 90%")
    return None


def wait_group_gone(proc, deadline):
    while True:
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            # On macOS, killpg(..., 0) can return EPERM while a group with an
            # exited/zombie leader is tearing down. Confirm via ps before passing.
            try:
                out = subprocess.check_output(
                    ["/bin/ps", "-g", str(proc.pid), "-o", "stat="],
                    timeout=2, text=True, stderr=subprocess.DEVNULL,
                )
            except subprocess.CalledProcessError:
                return True
            except (OSError, subprocess.SubprocessError):
                return False
            states = [s.strip() for s in out.splitlines() if s.strip()]
            if not states or all(s.startswith("Z") for s in states):
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def stop_group(proc):
    # Signal only the session created by this invocation, never an old PID.
    for sig, grace in ((signal.SIGINT, 8), (signal.SIGTERM, 5)):
        deadline = time.monotonic() + grace
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired as exc:
                raise Hold("child group exited but process wait timed out") from exc
            return
        try:
            proc.communicate(timeout=max(0.05, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            continue
        # Leader may exit before a grandchild closes stdio or exits on SIGTERM.
        if wait_group_gone(proc, deadline):
            return
    # Keep the group marker: later calls fail closed while it is still alive.
    raise Hold("child group still running after cancellation; inspect before retrying")


def read_json(path):
    if path.is_symlink() or not path.is_file():
        raise Failure("unsafe or missing JSON file")
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError) as exc:
        raise Failure("unreadable JSON file") from exc


class Guard:
    def __init__(self, home):
        self.home = home.resolve()
        self.dev = self.home / "dev"
        self.clones = self.dev / ".gitnexus-auto-sync/github.com/abhimehro"
        self.gn = self.home / ".gitnexus"
        self.cli = self.home / "Library/pnpm/bin/gitnexus"
        self.socket = self.home / ".ssh/1password-agent.sock"
        self.lock = None
        self.logfile = None
        self.swap = None
        self.busy = 0
        self.pressure_warn = 0
        self.watcher_stopped = False
        self.last_check = 0.0
        self.deadline = time.monotonic() + 6 * 3600
        self.env = {
            "HOME": str(self.home), "PATH": f"{PATH}:{self.home / '.local/bin'}",
            "LC_ALL": "C", "NO_COLOR": "1",
            "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
            "SSH_AUTH_SOCK": str(self.socket), "GITNEXUS_WORKER_POOL_SIZE": "1",
            "GITNEXUS_PARSE_CHUNK_CONCURRENCY": "1", "GITNEXUS_QUERY_MAX_RSS_MB": "768",
            "GITNEXUS_LBUG_BUFFER_POOL_SIZE": str(256 * 1024 ** 2),
            "GITNEXUS_NO_UPDATE_CHECK": "1", "NO_UPDATE_NOTIFIER": "1",
            "OMP_NUM_THREADS": "1", "RAYON_NUM_THREADS": "1",
        }

    @contextlib.contextmanager
    def locked(self):
        # The file is permanent. Unlinking a locked inode lets two owners in.
        root = self.home / ".local/state/repo-maintenance"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.resolve() != root or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o022:
            raise Hold("unsafe guard directory")
        with private_file(root / "writer.lock") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Hold("busy: another maintenance job holds the lock") from exc
            lock.seek(0)
            marker = lock.read(32).strip()
            if marker:
                if not marker.isdecimal() or not 1 < int(marker) < 2**31:
                    raise Hold("invalid writer group marker")
                try:
                    os.killpg(int(marker), 0)
                except ProcessLookupError:
                    lock.truncate(0)
                    lock.flush()
                except PermissionError as exc:
                    raise Hold("busy or reused process group marker; inspect writer.lock") from exc
                else:
                    raise Hold("busy: previous child group is still alive")
            self.lock = lock
            try:
                yield
            finally:
                self.lock = None

    def log(self, message):
        line = f"[{now().isoformat(timespec='seconds')}] {message}"
        print(line, flush=True)
        if self.logfile:
            with private_file(self.logfile) as stream:
                stream.write(line + "\n")

    def monitor(self, group=0):
        start = time.monotonic()
        if start >= self.deadline:
            raise BatchTimeout("batch timeout (6h) reached; leaving active work unstopped")
        pressure, load, free, swap = telemetry()
        if self.swap is None:
            self.swap = swap
        if pressure >= 4 or pressure <= 0 or free < (8 if group else 10) or swap - self.swap > 512:
            raise Hold(f"pressure={pressure} free={free:.1f}GiB swap_delta={swap-self.swap:.0f}MiB")
        if pressure == 1:
            self.pressure_warn = 0
        elif pressure == 2:
            if not group:
                self.pressure_warn = 0
                raise Hold(f"pressure={pressure} free={free:.1f}GiB swap_delta={swap-self.swap:.0f}MiB")
            self.pressure_warn += 1
            if self.pressure_warn >= 3:
                raise Hold(f"pressure={pressure} free={free:.1f}GiB swap_delta={swap-self.swap:.0f}MiB")
        else:
            raise Hold(f"pressure={pressure} free={free:.1f}GiB swap_delta={swap-self.swap:.0f}MiB")
        self.busy = self.busy + 1 if load > 1.25 else 0
        if self.busy >= 3 or (not group and load > 1):
            raise Hold(f"load per core={load:.2f}")
        competitor = competing(group)
        if competitor:
            raise Hold(competitor)
        if time.monotonic() - start > 4:
            raise Hold("system probes delayed")
        self.last_check = time.monotonic()

    def capture(self, proc, end):
        # Keep bounded tails in RAM. Long-running analyzers can print thousands
        # of progress records; no raw output is copied to disk or launchd logs.
        output = {proc.stdout: bytearray(), proc.stderr: bytearray()}
        with selectors.DefaultSelector() as streams:
            for stream in output:
                if stream:
                    streams.register(stream, selectors.EVENT_READ)
            while streams.get_map() or proc.poll() is None:
                tick = time.monotonic()
                if tick >= end:
                    raise Hold("command deadline reached")
                if tick - self.last_check > 12:
                    raise Hold("system stopped responding")
                if tick - self.last_check >= 3:
                    self.monitor(proc.pid)
                wait = min(1.0, end - tick)
                if not streams.get_map():
                    try:
                        proc.wait(timeout=wait)
                    except subprocess.TimeoutExpired:
                        continue
                for key, _ in streams.select(wait) if streams.get_map() else ():
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        streams.unregister(key.fileobj)
                        continue
                    tail = output[key.fileobj]
                    tail.extend(chunk)
                    if len(tail) > 1024**2:
                        if proc.args[0] == "git" and key.fileobj is proc.stdout:
                            raise Hold("Git inventory too large to validate safely")
                        del tail[:-1024**2]
        return tuple(output[s].decode(errors="replace") for s in (proc.stdout, proc.stderr))

    def run(self, args, cwd=None, timeout=30, *, ok=(0,), merged=False):
        if self.lock is None:
            raise Hold("missing writer lock")
        start = time.monotonic()
        if start >= self.deadline:
            raise BatchTimeout("batch timeout (6h) reached; leaving active work unstopped")
        if start - self.last_check >= 3:
            self.monitor()
        end = start + timeout
        env = self.env.copy()
        is_analyze = args[:2] == [str(self.cli), "analyze"]
        if is_analyze:
            # The small reader pool is not a suitable cap for a graph writer.
            env.pop("GITNEXUS_LBUG_BUFFER_POOL_SIZE", None)
        try:
            proc = subprocess.Popen(
                args, cwd=cwd or self.home, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merged else subprocess.PIPE,
                start_new_session=True, pass_fds=(self.lock.fileno(),) if is_analyze else (),
            )
        except OSError as exc:
            raise Failure("required executable or working directory unavailable") from exc
        try:
            self.lock.truncate(0)
            self.lock.write(str(proc.pid))
            self.lock.flush()
            out, err = self.capture(proc, end)
        except BatchTimeout:
            # Documented 6h behavior: alert and exit without killing an active analyzer.
            # Keep proc.pid in writer.lock so later runs detect and recover safely.
            self.log(f"ALERT: batch timeout (6h) reached; leaving child group {proc.pid} running")
            raise
        except BaseException:
            stop_group(proc)
            self.lock.truncate(0)
            self.lock.flush()
            raise
        finally:
            proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            self.lock.truncate(0)
            self.lock.flush()
        else:
            raise Hold("child group still running after parent exited")
        if proc.returncode not in ok:
            diagnostic = err + out
            if "MODULE_NOT_FOUND" in diagnostic and args[0] == str(self.cli):
                raise Hold("GitNexus pnpm module missing; restore the pinned RC, not the global fallback")
            if re.search("heap limit|out of memory|allocation failed|ENOSPC", diagnostic, re.IGNORECASE):
                raise Hold("out of memory or disk space; no automatic retry this run")
            if "ERR_DLOPEN_FAILED" in diagnostic:
                raise Hold("pinned CLI native dependency failed to load")
            if proc.returncode < 0:
                raise Hold(f"child stopped by signal {-proc.returncode}")
            tool = Path(args[0]).name
            raise Failure(f"{tool} exit={proc.returncode}")
        return out.strip()

    def git(self, repo, *args, timeout=20):
        try:
            return self.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                             "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
                            cwd=repo, timeout=timeout)
        except Hold:
            raise
        except Failure as exc:
            raise Failure(f"git {args[0]} failed: {exc}") from exc

    def checkout(self, repo):
        if (repo.resolve() != repo or not (repo / ".git").is_dir()
                or (repo / ".git").is_symlink() or (repo / ".gitnexus").is_symlink()
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", repo.name)):
            raise Failure("not an independent checkout or unsafe path")
        if any((repo / ".git" / flag).exists() for flag in BUSY_FILES):
            raise Failure("Git operation in progress")
        if self.git(repo, "rev-parse", "--show-toplevel") != str(repo):
            raise Failure("checkout root mismatch")
        # A clean porcelain status cannot account for these index bits.
        tracked = self.git(repo, "ls-files", "-v", "-z")
        if any(item.startswith("S ") or item[:1].islower() for item in tracked.split("\0")):
            raise Failure("worktree paths hidden by Git index flags; left untouched")
        if self.git(repo, "status", "--porcelain=v1", "--untracked-files=normal",
                    "--ignore-submodules=none"):
            raise Failure("staged, unstaged or untracked work; left untouched")
        branch = self.git(repo, "symbolic-ref", "--short", "HEAD")
        head = self.git(repo, "rev-parse", "--verify", "HEAD")
        if not branch or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", head):
            raise Failure("no named branch with a commit")
        return branch, head

    def repair_stranded_gitnexusrc(self, repo, branch):
        # Only after the watcher reports stopped, move a stranded untracked root
        # .gitnexusrc into .git/stranded/ if the matching local origin branch tracks it.
        if not self.watcher_stopped:
            return
        if (repo.resolve() != repo or not (repo / ".git").is_dir()
                or (repo / ".git").is_symlink()
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", repo.name)):
            return
        rc = repo / ".gitnexusrc"
        if rc.is_symlink() or not rc.is_file():
            return
        expected = f"git@github.com:abhimehro/{repo.name}.git"
        if (self.git(repo, "symbolic-ref", "--short", "HEAD") != branch
                or self.git(repo, "remote", "get-url", "origin") != expected):
            return
        status = self.git(repo, "status", "--porcelain=v1", "--untracked-files=normal", "--", ".gitnexusrc")
        if status != "?? .gitnexusrc":
            return
        tracked = self.git(repo, "ls-tree", "--name-only", f"refs/remotes/origin/{branch}", "--", ".gitnexusrc")
        if tracked != ".gitnexusrc":
            return
        stranded_root = repo / ".git/stranded"
        if stranded_root.is_symlink():
            raise Failure("unsafe .git/stranded path")
        stranded_root.mkdir(mode=0o700, exist_ok=True)
        dest_dir = Path(tempfile.mkdtemp(prefix="gitnexusrc-", dir=stranded_root))
        os.replace(rc, dest_dir / ".gitnexusrc")
        self.log(f"{repo.name} repaired stranded untracked .gitnexusrc")

    def update(self, repo, branch):
        if repo.parent != self.clones or MIRRORS.get(repo.name) != branch:
            raise Failure("not an approved mirror")
        self.repair_stranded_gitnexusrc(repo, branch)
        actual, old = self.checkout(repo)
        expected = f"git@github.com:abhimehro/{repo.name}.git"
        ref = f"refs/heads/{branch}"
        tracking = f"refs/remotes/origin/{branch}"
        if (actual != branch or self.git(repo, "remote", "get-url", "origin") != expected
                or self.git(repo, "rev-parse", "--abbrev-ref", "@{upstream}") != f"origin/{branch}"):
            raise Failure("wrong origin, branch or upstream")
        # Never checkout -B, clean generated overlays, or update another branch.
        # Explicitly override the user's fetch.prune setting for this one ref.
        self.git(repo, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                 "--no-auto-maintenance", "--no-prune", "--no-prune-tags", "--refmap=",
                 "origin", f"{ref}:{tracking}", timeout=60)
        target = self.git(repo, "rev-parse", "--verify", tracking)
        if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", target):
            raise Failure("invalid remote commit")
        if self.checkout(repo) != (branch, old):
            raise Failure("HEAD moved while fetching")
        if target != old:
            self.git(repo, "merge-base", "--is-ancestor", old, target)
            # Refuse to overwrite ignored files (matching merge --no-overwrite-ignore).
            changed = {p for p in self.git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", old, target).split("\0") if p}
            ignored = {p for p in self.git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z").split("\0") if p}
            if changed & ignored:
                raise Failure("fast-forward would overwrite ignored file")
            # Bind the ref CAS strictly to refs/heads/<branch> so a concurrent
            # `git switch` can never cause another branch ref to be fast-forwarded.
            # Note: Git's files backend couples HEAD.lock with referent updates, so
            # no pure CLI call locks HEAD symref + worktree update simultaneously.
            self.git(repo, "update-ref", "-m", "gitnexus-auto-sync: fast-forward", ref, target, old)
            if self.git(repo, "symbolic-ref", "--short", "HEAD") != branch:
                raise Failure("HEAD switched away during fast-forward; branch ref updated only")
            try:
                self.git(repo, "read-tree", "-m", "-u", old, target, timeout=60)
            except Failure:
                if self.git(repo, "symbolic-ref", "--short", "HEAD") == branch:
                    with contextlib.suppress(Failure):
                        self.git(repo, "update-ref", "-m", "gitnexus-auto-sync: rollback", ref, old, target)
                raise
        if self.checkout(repo) != (branch, target):
            raise Failure("fast-forward not verified")
        return target

    def verify_rc(self):
        if self.run([str(self.cli), "--version"], timeout=12) != RC:
            raise Hold(f"expected pnpm GitNexus {RC}; refusing a different version")
        state = self.run([str(self.cli), "auto-sync", "status"], timeout=15)
        if not re.search(r"^state=stopped(?:\s|$)", state, re.MULTILINE):
            raise Hold("native watcher already running or state unknown; not stopping it")
        self.watcher_stopped = True

    def authenticate(self):
        raw = os.environ.get("GITNEXUS_SSH_PROBE_TIMEOUT", "60")
        if not re.fullmatch(r"[1-9][0-9]{0,2}", raw) or int(raw) > 120:
            raise Failure("GITNEXUS_SSH_PROBE_TIMEOUT must be 1-120 seconds")
        # Only ask for a signature if 1Password has identities. Never log the banner.
        if not self.socket.is_socket():
            raise SSHUnavailable("1Password agent socket unavailable")
        try:
            self.run(["/usr/bin/ssh-add", "-l"], timeout=5)
        except Hold:
            raise
        except Failure as exc:
            raise SSHUnavailable("1Password agent has no active identity") from exc
        ssh = ["/usr/bin/ssh", "-S", "none", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
               "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
               "-o", f"IdentityAgent={self.socket}"]
        try:
            result = self.run([*ssh, "-T", "git@github.com"], timeout=int(raw), ok=(0, 1), merged=True)
        except Hold:
            raise
        except Failure as exc:
            raise SSHUnavailable("GitHub SSH authentication unavailable") from exc
        if "You've successfully authenticated" not in result:
            raise SSHUnavailable("GitHub SSH authentication unavailable")
        self.env["GIT_SSH_COMMAND"] = shlex.join(ssh)

    def projects(self):
        # PyYAML is already pinned in this project's requirements. Refuse policy drift.
        try:
            import yaml
        except ImportError as exc:
            raise Hold("PyYAML unavailable; cannot validate mirror policy") from exc
        config = self.gn / "watch_config.yml"
        if config.is_symlink() or not config.is_file() or config.stat().st_size > 65536:
            raise Hold("missing or unsafe watch configuration")
        try:
            cfg = yaml.safe_load(config.read_bytes())
        except yaml.YAMLError as exc:
            raise Hold("invalid watch configuration") from exc
        if (not isinstance(cfg, dict) or type(cfg.get("max_concurrency")) is not int
                or cfg["max_concurrency"] != 1 or not isinstance(cfg.get("projects"), list)):
            raise Hold("require max_concurrency: 1 and a project list")
        if (cfg.get("analyze_timeout") != "30m" or cfg.get("repo_git_timeout") != "1m"
                or cfg.get("analyze_failure_threshold") != 3):
            raise Hold("unexpected timeout or retry policy")
        result = {}
        for item in cfg["projects"]:
            if (not isinstance(item, dict) or set(item) != {"local_path", "branches", "remote_urls", "overwrite_local_changes"}
                    or item["local_path"] != str(self.dev / ".gitnexus-auto-sync")
                    or item["overwrite_local_changes"] is not False
                    or not isinstance(item["remote_urls"], list) or len(item["remote_urls"]) != 1):
                raise Hold("unsafe or unsupported mirror policy")
            match = re.fullmatch(r"git@github\.com:abhimehro/([\w.-]+)\.git", str(item["remote_urls"][0]))
            if not match or match[1] not in MIRRORS or match[1] in result or item["branches"] != [MIRRORS[match[1]]]:
                raise Hold("unknown or duplicate project or branch")
            result[match[1]] = MIRRORS[match[1]]
        if result != MIRRORS:
            raise Hold("mirror list incomplete")
        return result

    def metadata(self, repo):
        root = repo / ".gitnexus"
        pointer = root / "store.json"
        if pointer.exists() or pointer.is_symlink():
            entry = read_json(pointer)
            slot = entry.get("checkoutSlot") if isinstance(entry, dict) else None
            if not isinstance(slot, str):
                raise Failure("invalid shared store pointer")
            root = Path(slot)
            if root.resolve() != root or not root.is_relative_to(self.gn / "stores"):
                raise Failure("unexpected shared store")
        path = root / "meta.json"
        if not path.exists() and not path.is_symlink():
            return {}
        meta = read_json(path)
        if (not isinstance(meta, dict) or meta.get("repoPath") != str(repo)
                or meta.get("storagePath") != str(root)):
            raise Failure("wrong repository in index metadata")
        return meta

    def usable(self, repo, branch, head, meta, vectors):
        stats = meta.get("stats") or {}
        caps = meta.get("capabilities") or {}
        if (meta.get("lastCommit") != head or meta.get("branch") != branch
                or meta.get("runnerIdentity", {}).get("cliVersion") != RC
                or meta.get("indexCoverage", {}).get("dirtyPaths") != []
                or caps.get("graph", {}).get("status") != "available"
                or caps.get("fts", {}).get("status") != "available"
                or not stats.get("files") or not stats.get("nodes")
                or (vectors and (not stats.get("embeddings")
                    or caps.get("vectorSearch", {}).get("status") not in {"vector-index", "exact-scan"}))):
            return False
        # Challenge the graph with a real, local path, not just a row count.
        # Restrict characters before building the literal for this read-only query.
        path = next((name for name in meta.get("fileHashes", {})
                     if re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", name)
                     and ".." not in name.split("/") and (repo / name).is_file()
                     and (repo / name).resolve().is_relative_to(repo)), None)
        if not path:
            raise Failure("no verifiable local file in index receipt")
        query = f"MATCH (f:File) WHERE f.filePath = '{path}' RETURN f.filePath LIMIT 1"
        result = self.run([str(self.cli), "cypher", query, "--repo", "."], cwd=repo, timeout=25)
        try:
            data = json.loads(result)
        except ValueError as exc:
            raise Failure("invalid graph query response") from exc
        stale = data.get("staleness", {})
        return (not data.get("error") and not data.get("partial") and not data.get("truncated")
                and data.get("row_count") == 1 and path in data.get("markdown", "")
                and stale.get("measuredAgainst") == "HEAD"
                and stale.get("status") == "current" and stale.get("branch") == branch
                and stale.get("lastCommit") == head)

    def index(self, repo, alias=None, *, expected=None):
        if repo.name == "repoprompt-ce":
            raise Hold("RepoPrompt heap failures need a separate approved recovery plan")
        branch, head = self.checkout(repo)
        if expected is not None and head != expected:
            raise Hold("HEAD changed between fast-forward and analysis")
        rc = repo / ".gitnexusrc"
        policy = read_json(rc) if rc.exists() or rc.is_symlink() else {}
        if not isinstance(policy, dict) or set(policy) - {"embeddings"}:
            raise Failure("review nonstandard .gitnexusrc before indexing")
        if "embeddings" in policy and not isinstance(policy["embeddings"], bool):
            raise Failure("review custom embeddings limit before indexing")
        if repo.name in VECTORS and policy.get("embeddings") is not True:
            raise Failure("required embeddings policy missing")
        old = self.metadata(repo)
        vectors = bool(policy.get("embeddings") or old.get("stats", {}).get("embeddings"))
        if vectors and policy.get("embeddings") is False:
            raise Failure("refusing to reduce existing embeddings coverage")
        if self.usable(repo, branch, head, old, vectors):
            if self.checkout(repo) != (branch, head):
                raise Hold("checkout changed during graph verification")
            self.log(f"{repo.name} CURRENT head={head[:12]} query=ok")
            return
        args = [str(self.cli), "analyze", "--index-only", "--workers", "1",
                "--resource-budget", "5120"]
        if alias:
            args.extend(["--name", alias])
        if "pdg" in old:
            args.append("--pdg")
        limit = old.get("indexCoverage", {}).get("maxFileSizeBytes", 524288)
        if limit > 524288:
            args.extend(["--max-file-size", str((limit + 1023) // 1024)])
        if vectors and "embeddings" not in policy:
            args.append("--embeddings")
        self.monitor()
        self.log(f"{repo.name} analyzing head={head[:12]} workers=1")
        try:
            self.run(args, cwd=repo, timeout=1800)
        except Hold:
            # Do not start Git or clear a surviving worker's lock after cancellation.
            self.log(f"{repo.name} analysis interrupted; inspect checkout before retry")
            raise
        except Failure:
            if self.checkout(repo) != (branch, head):
                raise Hold("checkout changed during failed analysis")
            raise
        if self.checkout(repo) != (branch, head):
            raise Hold("checkout changed during analysis; review, do not discard")
        meta = self.metadata(repo)
        if (not self.usable(repo, branch, head, meta, vectors)
                or ("pdg" in old and "pdg" not in meta)
                or meta.get("indexCoverage", {}).get("maxFileSizeBytes", 0) < limit):
            raise Failure("index or coverage not verified")
        if self.checkout(repo) != (branch, head):
            raise Hold("checkout changed during final graph verification")
        self.log(f"{repo.name} ANALYZED head={head[:12]} query=ok")

    def batch(self, targets, action):
        failed = 0
        if not targets:
            raise Failure("no eligible targets configured")
        for repo in targets:
            name = repo.name if re.fullmatch(r"[\w.-]+", repo.name) else "invalid-name"
            try:
                self.monitor()
                action(repo)
            except Hold:
                self.log(f"{name} HELD; stopping batch")
                raise
            except Failure as exc:
                self.log(f"{name} INCOMPLETE: {exc}")
                failed += 1
        self.log(f"targets={len(targets)} verified={len(targets)-failed} incomplete={failed}")
        if failed:
            raise Failure("incomplete batch; see per-repository log")

    def preview(self, paths):
        def one(repo):
            if repo.parent != self.dev or (repo / ".trunk").is_symlink():
                raise Failure("not an independent top-level project")
            config = repo / ".trunk/trunk.yaml"
            if not config.is_file() or config.is_symlink():
                raise Failure("missing or unsafe Trunk configuration")
            before = self.checkout(repo)
            self.git(repo, "ls-files", "--error-unmatch", "--", ".trunk/trunk.yaml")
            try:
                output = self.run(["trunk", "upgrade", "--dry-run", "--no-progress"],
                                  cwd=repo, timeout=180, merged=True)
            except Hold:
                raise
            except Failure:
                if self.checkout(repo) != before:
                    raise Hold("checkout changed during failed preview; review manually")
                raise
            if self.checkout(repo) != before:
                raise Hold("checkout changed during preview; review manually")
            # Only version transitions, not arbitrary plugin output, belong in logs.
            changes = re.findall(r"\b[\w.-]+@v?\d+(?:\.\d+){1,3}\b", output)
            self.log(f"{repo.name} PREVIEW head={before[1][:12]} versions={','.join(changes[:30]) or 'see Trunk'}")

        if not paths:
            paths = [p for p in sorted(self.dev.iterdir()) if not p.name.startswith(".")
                     and not p.is_symlink() and (p / ".trunk/trunk.yaml").is_file()]
        self.batch(paths, one)

    def sync(self, manual):
        # Keep the existing per-day ledger. launchd supplies the retry slots;
        # never loop waiting for 1Password or leave a watcher behind.
        day = now().strftime("%Y%m%d")
        ledger = self.gn / "watch" / f"auto-sync-runs-{day}.json"
        runs = []
        if not manual:
            if ledger.parent.resolve() != ledger.parent:
                raise Hold("unsafe watcher directory")
            ledger.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            if ledger.exists() or ledger.is_symlink():
                runs = read_json(ledger)
            if not isinstance(runs, list) or not all(isinstance(r, dict) for r in runs):
                raise Hold("invalid ledger; not overwriting")
            if any(r.get("outcome") == "cycle-complete" for r in runs):
                self.log("SKIPPED: a cycle already completed today")
                return
            failures = sum(1 for r in runs if r.get("outcome") != "held")
            if failures >= 3 or len(runs) >= 6:
                raise Hold("daily retry limit reached")

        outcome = "cycle-failed"
        detail = "safety check or repository failed"
        try:
            self.monitor()
            projects = self.projects()
            self.verify_rc()
            self.authenticate()

            def refresh(repo):
                target = self.update(repo, projects[repo.name])
                self.index(repo, "github.com/abhimehro/" + repo.name, expected=target)

            self.batch([self.clones / name for name in projects], refresh)
            outcome = "cycle-complete"
            detail = f"{len(projects)} HEADs and graph queries verified"
        except SSHUnavailable:
            outcome = "ssh-unavailable-skip"
            detail = "1Password SSH unavailable"
            raise
        except Hold as exc:
            outcome = "held"
            detail = str(exc)
            raise
        finally:
            if not manual:
                runs.append({"time": now().isoformat(timespec="seconds"), "outcome": outcome,
                             "detail": detail, "log": self.logfile.name if self.logfile else ""})
                tmp_path = None
                try:
                    with tempfile.NamedTemporaryFile("w", dir=ledger.parent, delete=False) as tmp:
                        tmp_path = tmp.name
                        json.dump(runs, tmp, indent=2)
                        tmp.write("\n")
                        tmp.flush()
                        os.fsync(tmp.fileno())
                    os.replace(tmp_path, ledger)
                    tmp_path = None
                finally:
                    if tmp_path:
                        with contextlib.suppress(OSError):
                            os.unlink(tmp_path)

    def execute(self, args):
        with self.locked():
            if args.mode == "check":
                self.monitor()
                self.verify_rc()
                self.log(f"admission OK, GitNexus {RC}; no index requested")
                return
            logdir = self.home / "Library/Logs/maintenance"
            logdir.mkdir(parents=True, mode=0o700, exist_ok=True)
            prefix = "gitnexus-auto-sync" if args.mode == "sync" else "gitnexus-safe"
            filename = f"{prefix}-{now():%Y%m%d-%H%M%S}-{os.getpid()}.log"
            self.logfile = logdir / ("trunk_upgrade_guarded.log" if args.mode == "trunk" else filename)
            self.log(f"start mode={args.mode} pid={os.getpid()}")
            try:
                if args.mode == "sync":
                    self.sync(args.manual)
                elif args.mode == "trunk":
                    self.preview([Path(p).absolute() for p in args.paths])
                else:
                    repo = Path(args.path).absolute()
                    if repo.parent != self.dev:
                        raise Failure("choose a top-level checkout in ~/dev")
                    self.monitor()
                    self.verify_rc()
                    self.index(repo)
            except Failure as exc:
                self.log(f"end status={'held' if isinstance(exc, Hold) else 'incomplete'} reason={exc}")
                raise
            self.log("end wrapper_exit=0")


def interrupted(_signum, _frame):
    raise Hold("interrupted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("check", help="check resource and version admission only")
    modes.add_parser("analyze", help="index one clean ~/dev checkout").add_argument("path", nargs="?", default=".")
    modes.add_parser("sync", help="synchronize approved mirrors").add_argument("--manual", action="store_true")
    modes.add_parser("trunk", help="preview upgrades only").add_argument("paths", nargs="*")
    args = parser.parse_args()
    os.umask(0o077)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        os.nice(5)
        Guard(Path.home()).execute(args)
    except Hold as exc:
        print(f"HELD: {exc}", file=sys.stderr)
        return 75
    except Failure as exc:
        print(f"INCOMPLETE: {exc}", file=sys.stderr)
        return 3
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {type(exc).__name__}; inspect maintenance state", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
