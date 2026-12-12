#!/usr/bin/env python3
# pylint: disable=invalid-name
"""Antigravity PreToolUse defense-in-depth safety guard for proactive workflows."""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any

try:
    import proactive_policy as policy
    from proactive_shell import as_path, home_dir
except (ImportError, SyntaxError):
    # A missing deployment asset must not cause Antigravity to ignore the hook.
    if __name__ != "__main__":
        raise
    sys.stdout.write(
        json.dumps(
            {
                "decision": "deny",
                "reason": "Proactive guard runtime is incomplete; redeploy the hook.",
            }
        )
        + "\n"
    )
    raise SystemExit(0) from None

PROACTIVE_PREFIX = "[PROACTIVE-SWEEP]"
ONE_DAY_SECONDS = 86400
DRAFT_LENSES = frozenset({"bolt", "palette", "code-health"})
LENSES = DRAFT_LENSES | {"sentinel"}
UNRESOLVED_LENS = "unresolved"
LENS_OBSERVATIONS = LENSES | {UNRESOLVED_LENS}
FILE_TOOLS = frozenset(
    {"write_file", "edit_file", "multi_edit_file", "replace_file_content"}
)
FILE_PATH_KEYS = ("Path", "path", "TargetFile", "targetFile", "filePath", "file_path")
COMMAND_KEYS = ("CommandLine", "command")
COMMAND_CWD_KEYS = ("Cwd", "cwd", "WorkingDirectory", "workingDirectory")
SESSION_STRING_FIELDS = ("cwd", "lastUserInput", "conversationId")

INVALID_PAYLOAD = "Blocked malformed Antigravity PreToolUse payload."


def _emit(decision: str, reason: str = "") -> int:
    out: dict[str, str] = {"decision": decision}
    if reason:
        out["reason"] = reason
    sys.stdout.write(json.dumps(out) + "\n")
    return 0


def _save_private_json(path: Path, data: dict[str, Any]) -> None:
    """Replace a JSON file atomically with 0600/0700 permissions, ignoring OSError."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(stat.S_IRWXU)
        tmp_path = path.parent / f".tmp.{path.name}.{os.getpid()}.{time.time_ns()}"
        tmp_fd = os.open(
            tmp_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            stat.S_IRUSR | stat.S_IWUSR,
        )
        try:
            with open(tmp_fd, "w", encoding="utf-8", closefd=False) as tmp_file:
                tmp_file.write(json.dumps(data, indent=2) + "\n")
                tmp_file.flush()
            os.fsync(tmp_fd)
        finally:
            os.close(tmp_fd)
        os.replace(tmp_path, path)
    except OSError:
        pass


def _has_worktree_workspace(paths: list[Path], worktrees: Path) -> bool:
    return any(policy.is_under_root(path, worktrees) for path in paths)


def _worktrees_dir() -> Path:
    return home_dir() / ".gemini" / "antigravity" / "worktrees"


def _active_worktree_lens(path: Path, worktrees: Path) -> str | None:
    """Distinguish unresolved worktree metadata from paths with no active candidate."""
    if worktrees not in path.parents:
        return None
    worktree = worktrees / path.relative_to(worktrees).parts[0]
    git_file = worktree / ".git"
    try:
        # Only linked worktrees created by prepare carry this metadata.
        if not git_file.is_file():
            return UNRESOLVED_LENS
        link = git_file.read_text(encoding="utf-8").strip()
        if not link.startswith("gitdir: "):
            return UNRESOLVED_LENS
        git_dir = worktree / link.removeprefix("gitdir: ")
        backlink = (git_dir / "gitdir").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return UNRESOLVED_LENS
    if (git_dir / backlink).resolve() != git_file:
        return UNRESOLVED_LENS
    lens = policy.load_json_dict(git_dir / "proactive-meta.json").get("lens")
    return lens if isinstance(lens, str) and lens in LENSES else UNRESOLVED_LENS


def _timestamp(entry: Any) -> Any:
    return entry.get("timestamp") if isinstance(entry, dict) else entry


def _is_recent(entry: Any, now: float) -> bool:
    ts = _timestamp(entry)
    return type(ts) in (int, float) and now - ONE_DAY_SECONDS < ts <= now


def _recorded_lenses(entry: Any) -> set[str]:
    lenses = entry.get("lenses") if isinstance(entry, dict) else None
    if not isinstance(lenses, list):
        return set()
    return {
        lens for lens in lenses if isinstance(lens, str) and lens in LENS_OBSERVATIONS
    }


def _is_proactive_session(
    payload: dict[str, Any], session_paths: list[Path], worktrees: Path
) -> bool:
    """Identify a fresh proactive signal, independently of draft authorization."""
    return any(
        (
            os.environ.get("AGY_PROACTIVE_SESSION") == "1",
            bool(os.environ.get("AGY_PROACTIVE_LENS")),
            _has_worktree_workspace(session_paths, worktrees),
            payload.get("lastUserInput", "").lstrip().startswith(PROACTIVE_PREFIX),
        )
    )


def _session_paths(payload: dict[str, Any]) -> list[Path]:
    paths = [*payload.get("workspacePaths", []), payload.get("cwd", "")]
    return [path.resolve() for value in paths if value and (path := as_path(value))]


def _active_conversations(reg_path: Path, now: float) -> dict[str, Any]:
    return {
        conv: entry
        for conv, entry in policy.load_json_dict(reg_path).items()
        if _is_recent(entry, now)
    }


def _current_lenses(paths: list[Path], worktrees: Path) -> set[str]:
    lenses = {
        lens for path in paths if (lens := _active_worktree_lens(path, worktrees))
    }
    env_lens = os.environ.get("AGY_PROACTIVE_LENS")
    if env_lens in LENSES:
        lenses.add(env_lens)
    return lenses


def _active_lens(lenses: set[str]) -> str | None:
    if "sentinel" in lenses:
        return "sentinel"
    eligible = lenses & LENSES
    return next(iter(eligible)) if len(lenses) == len(eligible) == 1 else None


def _session_policy(
    payload: dict[str, Any], command_cwds: tuple[Path | None, ...] = ()
) -> policy.SessionPolicy:
    paths = _session_paths(payload)
    paths.extend(path.resolve() for path in command_cwds if path is not None)
    worktrees = _worktrees_dir().resolve()
    fresh_signal = _is_proactive_session(payload, paths, worktrees)
    conv_id = payload.get("conversationId", "").strip()
    reg_path = policy.reports_dir() / ".sweep-conversations.json"
    now = time.time()
    active = _active_conversations(reg_path, now)
    # Keep prior restrictions for the whole sweep. Switching to another lens
    # in the same conversation must not erase a Sentinel context.
    lenses = _recorded_lenses(active.get(conv_id)) | _current_lenses(paths, worktrees)
    if fresh_signal and conv_id:
        active[conv_id] = {"timestamp": now, "lenses": sorted(lenses)}
        _save_private_json(reg_path, active)

    lens = _active_lens(lenses)
    return policy.SessionPolicy(
        fresh_signal or conv_id in active, lens, _draft_pr_opt_in(lens)
    )


def _draft_pr_opt_in(lens: str | None) -> bool:
    env_lens = os.environ.get("AGY_PROACTIVE_LENS")
    return (
        os.environ.get("AGY_PROACTIVE_ALLOW_DRAFT_PR") == "1"
        and (env_lens is None or env_lens in LENSES)
        and lens in DRAFT_LENSES
    )


def _read_hook_payload() -> Any:
    return json.load(
        sys.stdin,
        parse_constant=policy.reject_json_constant,
        object_pairs_hook=policy.unique_json_object,
    )


def _checked_string(value: Any) -> str:
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("expected string")
    value.encode("utf-8")  # JSON can decode unpaired surrogates, which are not paths.
    return value


def _extract_arg_str(args: dict[str, Any], keys: tuple[str, ...]) -> str:
    values = {_checked_string(args[key]) for key in keys if key in args}
    if not values:
        return ""
    if len(values) != 1:
        raise ValueError("conflicting argument aliases")
    return values.pop()


def _verify_session_metadata(payload: dict[str, Any]) -> None:
    for field in SESSION_STRING_FIELDS:
        _checked_string(payload.get(field, ""))
    paths = payload.get("workspacePaths", [])
    if not isinstance(paths, list):
        raise TypeError("workspacePaths must be an array")
    for path in paths:
        _checked_string(path)


def verify_tool_payload(payload: Any) -> tuple[str, dict[str, Any]]:
    """Validate the envelope and guard-relevant metadata before dispatch."""
    envelope = _checked_object(payload)
    tool = _checked_object(envelope.get("toolCall"))
    name = _checked_string(tool.get("name"))
    if not name or name != name.strip():
        raise ValueError("invalid toolCall name")
    guarded = _is_guarded_tool(name)
    if not guarded:
        _normalize_optional_fields(envelope)
    _verify_session_metadata(envelope)
    # Other tools are observed for session tracking only. Their argument
    # schemas are owned by the tool provider, not this guard.
    args = _checked_object(tool.get("args")) if guarded else {}
    return name, args


def _is_guarded_tool(name: str) -> bool:
    return name == "run_command" or name in FILE_TOOLS


def _normalize_optional_fields(payload: dict[str, Any]) -> None:
    # Read-only and unrelated tools can omit default-valued session metadata.
    for field in (*SESSION_STRING_FIELDS, "workspacePaths"):
        if payload.get(field) is None:
            payload.pop(field, None)


def _checked_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("expected a JSON object")
    return value


def _hook_cwds(payload: dict[str, Any]) -> tuple[Path | None, ...]:
    if runner_cwd := as_path(payload.get("cwd", "")):
        return (runner_cwd,)
    # Without the runner's authoritative cwd, any mounted workspace root
    # could be where a relative file write lands.
    workspaces = tuple(
        path for value in payload.get("workspacePaths", []) if (path := as_path(value))
    )
    return workspaces or (None,)


def handle_tool_call(
    payload: dict[str, Any], tool_name: str, args: dict[str, Any]
) -> str | None:
    """Dispatch only validated tool calls; a missing guarded operand is invalid."""
    cwds = _tool_cwds(payload, tool_name, args)
    # A read-only tool can be the first event in a sweep. Record its context
    # before dispatch so the guard remembers the session on subsequent turns.
    session = _session_policy(payload, cwds)
    if tool_name in FILE_TOOLS:
        return _handle_file_tool(args, session, cwds)
    if tool_name == "run_command":
        return _handle_run_command(args, session, cwds)
    return None


def _tool_cwds(
    payload: dict[str, Any], tool_name: str, args: dict[str, Any]
) -> tuple[Path | None, ...]:
    candidates = _hook_cwds(payload)
    if tool_name != "run_command":
        return candidates
    override = _extract_arg_str(args, COMMAND_CWD_KEYS)
    if not override:
        return candidates
    return tuple(dict.fromkeys(as_path(override, cwd) for cwd in candidates))


def _handle_file_tool(
    args: dict[str, Any], session: policy.SessionPolicy, cwds: tuple[Path | None, ...]
) -> str | None:
    target = _extract_arg_str(args, FILE_PATH_KEYS)
    if not target.strip():
        raise ValueError("missing file target")
    reasons = (policy.check_file_target(target, session.proactive, cwd) for cwd in cwds)
    return next(filter(None, reasons), None)


def _handle_run_command(
    args: dict[str, Any], session: policy.SessionPolicy, cwds: tuple[Path | None, ...]
) -> str | None:
    cmd = _extract_arg_str(args, COMMAND_KEYS)
    if not cmd.strip():
        raise ValueError("missing shell command")
    bypass = args.get("BypassSandbox", False)
    if not isinstance(bypass, bool):
        raise TypeError("BypassSandbox must be a boolean")
    if session.proactive and bypass:
        return "The sandbox must remain enabled for proactive shell commands."
    reasons = (policy.evaluate_run_command(cmd, session, cwd) for cwd in cwds)
    return next(filter(None, reasons), None)


def main() -> int:
    """Read PreToolUse stdin and emit a decision Antigravity will honor."""
    try:
        payload = _read_hook_payload()
        tool_name, args = verify_tool_payload(payload)
        reason = handle_tool_call(payload, tool_name, args)
    except (
        AttributeError,
        ArithmeticError,
        LookupError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ):
        # SECURITY: Antigravity can ignore hook execution errors, so emit an
        # explicit denial instead of raising or exiting nonzero.
        return _emit("deny", INVALID_PAYLOAD)
    return _emit("deny", reason) if reason else _emit("allow")


if __name__ == "__main__":
    raise SystemExit(main())
