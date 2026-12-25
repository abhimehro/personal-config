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
SCHEDULED_WINDOWS = ((12, 30, 12, 34), (14, 0, 14, 4), (16, 0, 16, 4))
SHELL_BINS = {"sh", "bash", "zsh", "fish", "dash", "ksh"}
READONLY_BINS = {
    "grep", "rg", "egrep", "fgrep", "ag", "sed", "awk", "cat", "head", "tail",
    "less", "more", "echo", "printf", "ps", "pgrep", "pkill", "man", "which",
}
WRAPPER_BINS = {"env", "nice", "nohup", "timeout", "time", "exec", "npx"}
NODE_BINS = {"node", "bun", "deno"}
CLEANER_BINS = {"mo", "mole", "cleanmymac", "cmm", "CleanMyMac_5_CLI"}
INFO_FLAGS = {"-h", "--help", "-V", "--version"}
ENV_VALUE_FLAGS = {"-u", "--unset", "-C", "--chdir", "-P", "-S", "--split-string"}
TIMEOUT_VALUE_FLAGS = {"-s", "--signal", "-k", "--kill-after"}
EXEC_VALUE_FLAGS = {"-a"}
TIME_VALUE_FLAGS = {"-f", "-o"}
NPX_VALUE_FLAGS = {"-p", "--package", "-c", "--call", "--node-options", "--cache", "--userconfig"}
NODE_VALUE_FLAGS = {
    "-r", "--require", "--import", "--loader", "--experimental-loader",
    "--max-old-space-size", "-C", "--conditions", "--env-file",
}
NODE_EVAL_FLAGS = {"-e", "--eval", "-p", "--print"}
GITNEXUS_VALUE_FLAGS = {"--repo", "-r"}
TRUNK_VALUE_FLAGS = {"--config", "-c"}
PNPM_VALUE_FLAGS = {"--dir", "-C", "--store-dir", "--filter", "-F"}
SWIFT_VALUE_FLAGS = {"--package-path"}
BUSY_FILES = (
    "index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
    "rebase-apply", "rebase-merge", "sequencer",
)


def _skip_flags(args, value_flags, *, stop_at_dd=True):
    """Return positional tokens (and whether info flags appeared before `--`)."""
    positional = []
    info_seen = False
    after_dd = False
    i = 0
    while i < len(args):
        tok = args[i]
        if stop_at_dd and not after_dd and tok == "--":
            after_dd = True
            i += 1
            continue
        if not after_dd and tok.startswith("-"):
            if tok in INFO_FLAGS:
                info_seen = True
            if tok in value_flags and i + 1 < len(args):
                i += 2
                continue
            i += 1
            continue
        positional.append(tok)
        i += 1
    return positional, info_seen


def _first_script_index(args, value_flags):
    """Return index of the script token after value-taking node flags."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in NODE_EVAL_FLAGS or any(tok.startswith(f + "=") for f in NODE_EVAL_FLAGS):
            return None
        if tok == "--":
            return i + 1 if i + 1 < len(args) else None
        if tok in value_flags and i + 1 < len(args):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return i
    return None


def _match_gitnexus_args(args):
    positional, info_seen = _skip_flags(args, GITNEXUS_VALUE_FLAGS)
    if info_seen or not positional:
        return None
    sub = positional[0]
    if sub in {"analyze", "watch"}:
        return "gitnexus"
    if sub == "auto-sync":
        action = positional[1] if len(positional) > 1 else "start"
        if action in {"start", "restart"}:
            return "gitnexus"
    if sub == "embeddings" and any(a == "sync" for a in positional[1:]):
        return "gitnexus"
    return None


def _extract_env_split_arg(tokens, idx):
    """Return (matched, payload_or_none, next_idx) for env -S/--split-string forms."""
    tok = tokens[idx]
    if tok in {"-S", "--split-string"}:
        if idx + 1 < len(tokens):
            return True, tokens[idx + 1], idx + 2
        return True, None, idx + 1
    if tok.startswith("--split-string="):
        return True, tok.split("=", 1)[1], idx + 1
    if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
        for pos, ch in enumerate(tok[1:], start=1):
            if ch in {"u", "P", "C"}:
                break
            if ch == "S":
                rest = tok[pos + 1 :]
                if rest:
                    return True, rest, idx + 1
                if idx + 1 < len(tokens):
                    return True, tokens[idx + 1], idx + 2
                return True, None, idx + 1
    return False, None, idx


def _env_short_takes_next(tok):
    """Return True if a short-option bundle ends with a value-taking env flag."""
    if not tok.startswith("-") or tok.startswith("--") or len(tok) <= 1:
        return False
    for pos, ch in enumerate(tok[1:], start=1):
        if ch in {"u", "P", "C"}:
            return pos == len(tok) - 1
    return False


def competitor_category(command):
    """Match direct competing executable + subcommand, never raw argv text."""
    try:
        tokens = shlex.split(command)
        top_unbalanced = False
    except ValueError:
        tokens = command.split()
        top_unbalanced = True
    idx = 0
    expansions = 0
    while idx < len(tokens):
        base = Path(tokens[idx]).name
        if base in WRAPPER_BINS:
            idx += 1
            if base == "env":
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok == "--":
                        idx += 1
                        break
                    matched_s, payload, next_idx = _extract_env_split_arg(tokens, idx)
                    if matched_s:
                        # Fail conservatively when -S/--split-string cannot be parsed cleanly
                        # (unbalanced quotes, missing arg, or expansion depth limit) so
                        # unparseable env -S input never counts as "no competitor".
                        if top_unbalanced or payload is None or expansions >= 4:
                            return "env"
                        try:
                            expanded = shlex.split(payload) if payload else []
                        except ValueError:
                            return "env"
                        tokens = tokens[:idx] + expanded + tokens[next_idx:]
                        expansions += 1
                        continue
                    if (tok in ENV_VALUE_FLAGS or _env_short_takes_next(tok)) and idx + 1 < len(tokens):
                        idx += 2
                        continue
                    if tok.startswith("-") or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tok):
                        idx += 1
                        continue
                    break
                continue
            if base == "nice":
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok == "--":
                        idx += 1
                        break
                    if tok == "-n" and idx + 1 < len(tokens):
                        idx += 2
                        continue
                    if tok.startswith("-") or tok.lstrip("+-").isdecimal():
                        idx += 1
                        continue
                    break
                continue
            if base == "timeout":
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok == "--":
                        idx += 1
                        break
                    if tok in TIMEOUT_VALUE_FLAGS and idx + 1 < len(tokens):
                        idx += 2
                        continue
                    if tok.startswith("-") or re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", tok):
                        idx += 1
                        continue
                    break
                continue
            if base == "exec":
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok == "--":
                        idx += 1
                        break
                    if tok in EXEC_VALUE_FLAGS and idx + 1 < len(tokens):
                        idx += 2
                        continue
                    if tok.startswith("-"):
                        idx += 1
                        continue
                    break
                continue
            if base == "time":
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok == "--":
                        idx += 1
                        break
                    if tok in TIME_VALUE_FLAGS and idx + 1 < len(tokens):
                        idx += 2
                        continue
                    if tok.startswith("-"):
                        idx += 1
                        continue
                    break
                continue
            if base == "npx":
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok == "--":
                        idx += 1
                        break
                    if tok in NPX_VALUE_FLAGS and idx + 1 < len(tokens):
                        idx += 2
                        continue
                    if tok.startswith("-"):
                        idx += 1
                        continue
                    break
                continue
            # nohup
            while idx < len(tokens) and tokens[idx].startswith("-"):
                idx += 1
                if tokens[idx - 1] == "--":
                    break
            continue
        if base in {"pnpm", "pnpm.cjs"}:
            pos, info_seen = _skip_flags(tokens[idx + 1 :], PNPM_VALUE_FLAGS)
            if not info_seen and pos and pos[0] in {"exec", "dlx"}:
                sub_idx = tokens.index(pos[0], idx + 1)
                tokens = tokens[sub_idx + 1 :]
                idx = 0
                continue
        break
    if idx >= len(tokens):
        return None
    argv = tokens[idx:]
    exe = Path(argv[0]).name
    args = argv[1:]
    if exe in SHELL_BINS or exe in READONLY_BINS:
        return None
    if exe == "gitnexus":
        return _match_gitnexus_args(args)
    if exe in NODE_BINS:
        script_idx = _first_script_index(args, NODE_VALUE_FLAGS)
        if script_idx is None:
            return None
        script = args[script_idx]
        if re.search(r"(?:^|/)analyze-worker\.(?:[mc]?[jt]s)$", script):
            return "gitnexus"
        if script.endswith(("gitnexus/dist/cli/index.js", ".gitnexus/run.cjs")):
            return _match_gitnexus_args(args[script_idx + 1 :])
        if Path(script).name == "pnpm.cjs":
            return competitor_category(" ".join(shlex.quote(t) for t in args[script_idx:]))
        return None
    if exe == "trunk":
        pos, info_seen = _skip_flags(args, TRUNK_VALUE_FLAGS)
        if not info_seen and pos and pos[0] in {"check", "fmt", "upgrade"}:
            return "trunk"
        return None
    if exe == "xcodebuild":
        return None if _skip_flags(args, set())[1] else "build"
    if exe == "swift":
        pos, info_seen = _skip_flags(args, SWIFT_VALUE_FLAGS)
        if not info_seen and pos and pos[0] in {"build", "test"}:
            return "build"
        return None
    if exe == "cargo":
        cargo_args = [a for a in args if not a.startswith("+")]
        pos, info_seen = _skip_flags(cargo_args, set())
        if not info_seen and pos and pos[0] in {"build", "test"}:
            return "build"
        return None
    if exe in CLEANER_BINS:
        pos, info_seen = _skip_flags(args, set())
        if not info_seen and pos and pos[0] in {"clean", "purge"}:
            return "cleaner"
        return None
    if exe in {"pnpm", "pnpm.cjs"}:
        pos, info_seen = _skip_flags(args, PNPM_VALUE_FLAGS)
        if not info_seen and len(pos) >= 2 and pos[0] == "store" and pos[1] == "prune":
            return "cleaner"
        return None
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
    skip_pgid = str(group) if group else None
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
        if len(fields) == 4 and pid != self_pid and pgid != skip_pgid:
            category = competitor_category(fields[3])
            if category:
                return f"competing {category} process detected (pgid={pgid})"
    if not observed:
        raise Hold("CPU telemetry unavailable")
    if cpu / (os.cpu_count() or 1) >= 90:
        raise Hold("CPU utilization at or above 90%")
    return None


def group_alive(pgid):
    """Return False only when the process group is confirmed gone (or zombie-only)."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # On macOS, killpg(..., 0) can return EPERM while a group with an
        # exited/zombie leader is tearing down. Require clean ps evidence.
        try:
            res = subprocess.run(
                ["/bin/ps", "-g", str(pgid), "-o", "stat="],
                timeout=2, capture_output=True, text=True, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return True
        if res.returncode == 1 and not res.stderr.strip():
            return False
        if res.returncode != 0:
            return True
        states = [s.strip() for s in res.stdout.splitlines() if s.strip()]
        return bool(states) and not all(s.startswith("Z") for s in states)
    return True


def wait_group_gone(proc, deadline):
    while True:
        if not group_alive(proc.pid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _drain_and_wait(proc, deadline):
    """Bounded drain/discard loop so cancellation never buffers unbounded stdout/stderr."""
    open_streams = [s for s in (proc.stdout, proc.stderr) if s is not None and not s.closed]
    with selectors.DefaultSelector() as streams:
        for stream in open_streams:
            with contextlib.suppress(ValueError, OSError):
                streams.register(stream, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            if not streams.get_map() and proc.poll() is not None:
                return True
            wait = min(0.2, max(0.01, deadline - time.monotonic()))
            if not streams.get_map():
                try:
                    proc.wait(timeout=wait)
                    return True
                except subprocess.TimeoutExpired:
                    continue
            for key, _ in streams.select(wait):
                try:
                    chunk = os.read(key.fd, 65536)
                except OSError:
                    streams.unregister(key.fileobj)
                    continue
                if not chunk:
                    streams.unregister(key.fileobj)
    return proc.poll() is not None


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
        except PermissionError as exc:
            if not group_alive(proc.pid):
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired as wexc:
                    raise Hold("child group exited but process wait timed out") from wexc
                return
            raise Hold("permission denied signalling child group; inspect before retrying") from exc
        _drain_and_wait(proc, deadline)
        # Leader may exit before a grandchild closes stdio or exits on SIGTERM.
        if wait_group_gone(proc, deadline):
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired as exc:
                raise Hold("child group exited but process wait timed out") from exc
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


def _safe_probe_path(repo, name):
    """Return True if name is a safe, regular relative file path inside repo."""
    if not isinstance(name, str) or not name or name.startswith("/") or name.endswith("/"):
        return False
    if any(ord(ch) < 32 or ch in "\x7f\u0085\u2028\u2029" for ch in name):
        return False
    parts = name.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return False
    candidate = repo / name
    try:
        return candidate.is_file() and candidate.resolve().is_relative_to(repo)
    except OSError:
        return False


def _cypher_string_literal(value):
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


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

    def _read_tail(self, stream):
        if stream is None:
            return ""
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        if size > 1024**2:
            stream.seek(size - 1024**2)
        else:
            stream.seek(0)
        return stream.read().decode(errors="replace")

    def capture(self, proc, end, *, file_handles=None):
        if file_handles is not None:
            # Disk-backed output avoids SIGPIPE if guard exits on BatchTimeout
            # or uninterruptible merge hold while the child continues running.
            while proc.poll() is None:
                tick = time.monotonic()
                if tick >= self.deadline:
                    raise BatchTimeout("batch timeout (6h) reached; leaving active work unstopped")
                if tick >= end:
                    raise Hold("command deadline reached")
                if tick - self.last_check > 12:
                    raise Hold("system stopped responding")
                if tick - self.last_check >= 3:
                    self.monitor(proc.pid)
                wait = min(1.0, end - tick, self.deadline - tick)
                try:
                    proc.wait(timeout=wait)
                except subprocess.TimeoutExpired:
                    continue
            return tuple(self._read_tail(h) for h in file_handles)
        # Keep bounded tails in RAM. Long-running analyzers can print thousands
        # of progress records; no raw output is copied to disk or launchd logs.
        output = {proc.stdout: bytearray(), proc.stderr: bytearray()}
        with selectors.DefaultSelector() as streams:
            for stream in output:
                if stream:
                    streams.register(stream, selectors.EVENT_READ)
            while streams.get_map() or proc.poll() is None:
                tick = time.monotonic()
                if tick >= self.deadline:
                    raise BatchTimeout("batch timeout (6h) reached; leaving active work unstopped")
                if tick >= end:
                    raise Hold("command deadline reached")
                if tick - self.last_check > 12:
                    raise Hold("system stopped responding")
                if tick - self.last_check >= 3:
                    self.monitor(proc.pid)
                wait = min(1.0, end - tick, self.deadline - tick)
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

    def run(self, args, cwd=None, timeout=30, *, ok=(0,), merged=False, allow_cancel=True, file_output=False):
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
        keep_lock = is_analyze or not allow_cancel
        use_files = file_output or is_analyze
        if is_analyze:
            # The small reader pool is not a suitable cap for a graph writer.
            env.pop("GITNEXUS_LBUG_BUFFER_POOL_SIZE", None)
        with contextlib.ExitStack() as stack:
            out_file = None
            err_file = None
            if use_files:
                out_file = stack.enter_context(tempfile.TemporaryFile(mode="w+b"))
                err_file = None if merged else stack.enter_context(tempfile.TemporaryFile(mode="w+b"))
                stdout_arg = out_file
                stderr_arg = subprocess.STDOUT if merged else err_file
            else:
                stdout_arg = subprocess.PIPE
                stderr_arg = subprocess.STDOUT if merged else subprocess.PIPE
            proc = None
            try:
                with _defer_interrupts():
                    try:
                        proc = subprocess.Popen(
                            args, cwd=cwd or self.home, env=env, stdin=subprocess.DEVNULL,
                            stdout=stdout_arg, stderr=stderr_arg,
                            start_new_session=True,
                            pass_fds=(self.lock.fileno(),) if keep_lock else (),
                        )
                    except OSError as exc:
                        raise Failure("required executable or working directory unavailable") from exc
                    self.lock.truncate(0)
                    self.lock.write(str(proc.pid))
                    self.lock.flush()
                handles = (out_file, err_file) if use_files else None
                out, err = self.capture(proc, end, file_handles=handles)
            except BatchTimeout:
                # Documented 6h behavior: alert and exit without killing an active child.
                # Keep proc.pid in writer.lock and unlinked temp files open in child (no SIGPIPE).
                self.log(f"ALERT: batch timeout (6h) reached; leaving child group {proc.pid} running")
                raise
            except Hold as exc:
                if proc is None:
                    raise
                if not allow_cancel:
                    self.log(f"ALERT: {exc}; leaving uninterruptible child group {proc.pid} running")
                    raise
                stop_group(proc)
                self.lock.truncate(0)
                self.lock.flush()
                raise
            except BaseException:
                if proc is None:
                    raise
                if not allow_cancel:
                    self.log(f"ALERT: interrupted; leaving uninterruptible child group {proc.pid} running")
                    raise
                stop_group(proc)
                self.lock.truncate(0)
                self.lock.flush()
                raise
            finally:
                if proc is not None:
                    if proc.stdout:
                        proc.stdout.close()
                    if proc.stderr:
                        proc.stderr.close()
        if not group_alive(proc.pid):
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

    def git(self, repo, *args, timeout=20, allow_cancel=True, file_output=False):
        try:
            return self.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                             "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
                            cwd=repo, timeout=timeout, allow_cancel=allow_cancel, file_output=file_output)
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
        # .gitnexusrc into .git/stranded/ if it is the sole change and the
        # matching local origin branch tracks it as a regular file blob.
        if not self.watcher_stopped:
            return
        if (repo.resolve() != repo or not (repo / ".git").is_dir()
                or (repo / ".git").is_symlink()
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", repo.name)):
            return
        if any((repo / ".git" / flag).exists() for flag in BUSY_FILES):
            return
        rc = repo / ".gitnexusrc"
        if rc.is_symlink() or not rc.is_file():
            return
        try:
            if self.git(repo, "rev-parse", "--show-toplevel") != str(repo):
                return
            tracked_flags = self.git(repo, "ls-files", "-v", "-z")
            if any(item.startswith("S ") or item[:1].islower() for item in tracked_flags.split("\0")):
                return
            expected = f"git@github.com:abhimehro/{repo.name}.git"
            if (self.git(repo, "symbolic-ref", "--short", "HEAD") != branch
                    or self.git(repo, "remote", "get-url", "origin") != expected):
                return
            status = self.git(repo, "status", "--porcelain=v1", "--untracked-files=normal",
                              "--ignore-submodules=none")
            if status != "?? .gitnexusrc":
                return
            tracked = self.git(repo, "ls-tree", f"refs/remotes/origin/{branch}", "--", ".gitnexusrc")
        except Hold:
            raise
        except Failure:
            return
        if not re.fullmatch(r"(?:100644|100755) blob [a-f0-9]{40,64}\t\.gitnexusrc", tracked):
            return
        stranded_root = repo / ".git/stranded"
        if stranded_root.is_symlink() or (stranded_root.exists() and not stranded_root.is_dir()):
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
        if target != old:
            self.git(repo, "merge-base", "--is-ancestor", old, target)
        if self.checkout(repo) != (branch, old):
            raise Failure("HEAD moved while fetching")
        if target != old:
            # Single-command merge avoids split update-ref/read-tree partial state
            # and honors ignored-file protection (incl. APFS case & D/F collisions).
            # allow_cancel=False + file_output=True ensure Hold/BatchTimeout propagate
            # without killing the merge mid-write or sending SIGPIPE.
            self.git(repo, "merge", "--ff-only", "--no-edit", "--no-overwrite-ignore",
                     "--no-autostash", target, timeout=60, allow_cancel=False, file_output=True)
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
                or meta.get("graphWriteCollapsed")
                or meta.get("incrementalInProgress")
                or caps.get("graph", {}).get("status") != "available"
                or caps.get("fts", {}).get("status") != "available"
                or not stats.get("files") or not stats.get("nodes")
                or (vectors and (not stats.get("embeddings")
                    or caps.get("vectorSearch", {}).get("status") not in {"vector-index", "exact-scan"}))):
            return False
        # Challenge the graph with a real, local path, not just a row count.
        # Validate containment and escape the Cypher literal safely.
        file_hashes = meta.get("fileHashes")
        path = next((name for name in (file_hashes if isinstance(file_hashes, dict) else ())
                     if _safe_probe_path(repo, name)), None)
        if not path:
            raise Failure("no verifiable local file in index receipt")
        literal = _cypher_string_literal(path)
        query = f"MATCH (f:File) WHERE f.filePath = {literal} RETURN f.filePath LIMIT 1"
        result = self.run([str(self.cli), "cypher", query, "--repo", "."], cwd=repo, timeout=25)
        try:
            data = json.loads(result)
        except ValueError as exc:
            raise Failure("invalid graph query response") from exc
        stale = data.get("staleness", {})
        markdown = data.get("markdown", "")
        path_matched = path in markdown or path.replace("|", "\\|") in markdown
        return (not data.get("error") and not data.get("partial") and not data.get("truncated")
                and data.get("row_count") == 1 and path_matched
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
        except Failure as e:
            if self.checkout(repo) != (branch, head):
                raise Hold("checkout changed during failed analysis") from e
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
            except Failure as e:
                if self.checkout(repo) != before:
                    raise Hold("checkout changed during failed preview; review manually") from e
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

    def _write_ledger(self, ledger, runs, outcome, detail):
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

    @staticmethod
    def _in_scheduled_window(current):
        hm = (current.hour, current.minute)
        return any((sh, sm) <= hm <= (eh, em) for sh, sm, eh, em in SCHEDULED_WINDOWS)

    def sync(self, manual):
        # Keep the existing per-day ledger. launchd supplies the retry slots;
        # never loop waiting for 1Password or leave a watcher behind.
        current = now()
        day = current.strftime("%Y%m%d")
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
            if not self._in_scheduled_window(current):
                self.log("SKIPPED: outside scheduled start windows (12:30-12:34, 14:00-14:04, 16:00-16:04)")
                self._write_ledger(ledger, runs, "wake-guard-skip", "outside scheduled start windows")
                return
            failures = sum(1 for r in runs if r.get("outcome") not in {"held", "wake-guard-skip"})
            non_skip = sum(1 for r in runs if r.get("outcome") != "wake-guard-skip")
            if failures >= 3 or non_skip >= 6:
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
                self._write_ledger(ledger, runs, outcome, detail)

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


_DEFER_SIGNALS = False
_PENDING_SIGNAL = None


def interrupted(signum, _frame):
    global _PENDING_SIGNAL
    if _DEFER_SIGNALS:
        _PENDING_SIGNAL = signum
        return
    raise Hold("interrupted")


@contextlib.contextmanager
def _defer_interrupts():
    global _DEFER_SIGNALS, _PENDING_SIGNAL
    prev = _DEFER_SIGNALS
    _DEFER_SIGNALS = True
    try:
        yield
    finally:
        _DEFER_SIGNALS = prev
        if not prev and _PENDING_SIGNAL is not None:
            _PENDING_SIGNAL = None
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
