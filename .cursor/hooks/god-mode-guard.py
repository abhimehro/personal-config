#!/usr/bin/env python3
"""Cursor hook adapter for the vendored grok-god-mode guard.

Maps Cursor hook JSON (beforeShellExecution, beforeReadFile, preToolUse) to the
Grok guard() stdin format. SECURITY: no network; delegates to godmode.py hook guard.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GODMODE = ROOT / ".grok/god-mode/godmode.py"


def _cursor_bash_event(data: dict) -> dict:
    cmd = data.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        raise ValueError("missing or invalid command")
    return {"toolName": "bash", "toolInput": {"command": cmd}}


def _cursor_read_event(data: dict, path_keys: tuple[str, ...] = ("path", "file_path")) -> dict:
    for key in path_keys:
        path = data.get(key)
        if isinstance(path, str) and path.strip():
            return {"toolName": "read", "toolInput": {"path": path}}
    raise ValueError("missing or invalid path")


def _parse_tool_input(inp) -> dict:
    if isinstance(inp, dict):
        return inp
    if isinstance(inp, str):
        try:
            parsed = json.loads(inp)
        except ValueError:
            return {"command": inp}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _pretool_shell_event(inp: dict) -> dict:
    return _cursor_bash_event({"command": inp.get("command") or inp.get("cmd")})


def _pretool_read_event(inp: dict) -> dict:
    return _cursor_read_event(inp, ("path", "file_path", "target_file"))


_SHELL_TOOLS = frozenset({"shell", "bash", "run_terminal_cmd", "terminal"})
_READ_TOOLS = frozenset({"read", "readfile", "tabread"})


_PRETOOL_BUILDERS = (
    (_SHELL_TOOLS, _pretool_shell_event),
    (_READ_TOOLS, _pretool_read_event),
)


def _cursor_from_pretooluse(data: dict) -> dict | None:
    tool = str(data.get("tool_name") or data.get("toolName") or "")
    inp = _parse_tool_input(data.get("tool_input") or data.get("toolInput") or data.get("arguments") or {})
    lowered = tool.lower()
    for names, builder in _PRETOOL_BUILDERS:
        if lowered in names:
            return builder(inp)
    if tool and any(inp.get(key) for key in ("path", "file_path", "target_file")):
        return {"toolName": tool, "toolInput": inp}
    return None


def _cursor_event(data: dict) -> dict | None:
    name = str(data.get("hook_event_name") or data.get("hookEventName") or "").lower()
    if name == "beforeshellexecution":
        return _cursor_bash_event(data)
    if name == "beforereadfile":
        return _cursor_read_event(data)
    if name == "pretooluse":
        if not (data.get("tool_name") or data.get("toolName")):
            raise ValueError("missing tool name")
        return _cursor_from_pretooluse(data)
    if name:
        return None

    # Accept legacy payloads that omit the event name.
    if data.get("tool_name") or data.get("toolName"):
        return _cursor_from_pretooluse(data)
    if "command" in data:
        return _cursor_bash_event(data)
    if "path" in data:
        return _cursor_read_event(data, ("path",))
    return None


def _failmode() -> str:
    mode = os.environ.get("GOD_MODE_GUARD_FAILMODE", "allow").strip().lower()
    return "deny" if mode == "deny" else "allow"


def _emit_permission(permission: str, agent_message: str = "") -> None:
    payload: dict = {"permission": permission}
    if permission == "deny" and agent_message:
        payload["agent_message"] = agent_message
    print(json.dumps(payload))


def _guard_failure(stderr_note: str) -> None:
    """Fail-safe when the guard subprocess or its output is unusable."""
    print(stderr_note, file=sys.stderr)
    if _failmode() == "deny":
        _emit_permission("deny", "grok-god-mode guard unavailable (fail-closed)")
    else:
        _emit_permission("allow")


def _parse_guard_deny(proc: subprocess.CompletedProcess[str]) -> tuple[bool, str]:
    """Return (is_explicit_deny, reason). is_explicit_deny False => treat as guard failure."""
    if proc.returncode != 2:
        return False, ""
    text = (proc.stdout or "").strip()
    if not text:
        return False, "guard denied with empty output"
    try:
        payload = json.loads(text)
    except ValueError:
        return False, "guard denied with non-JSON output"
    if payload.get("decision") != "deny":
        return False, "guard exit 2 without deny decision"
    return True, str(payload.get("reason") or "blocked by grok-god-mode guard")


_GUARD_CMD = [str(GODMODE), "hook", "guard"]


def _run_guard_subprocess(event: dict) -> subprocess.CompletedProcess[str] | None:
    env = os.environ.copy()
    env.setdefault("GOD_MODE_ROOT", str(ROOT))
    try:
        # SECURITY: spawn vendored guard only; argv is fixed (no shell).
        return subprocess.run(  # nosec B603
            [sys.executable, *_GUARD_CMD],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            env=env,
            timeout=5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        _guard_failure("god-mode-guard: guard subprocess timed out")
        return None
    except FileNotFoundError:
        _guard_failure("god-mode-guard: python interpreter not found")
        return None
    except OSError as exc:
        _guard_failure(f"god-mode-guard: guard subprocess failed ({exc.__class__.__name__})")
        return None


def main() -> None:
    if os.environ.get("GOD_MODE_GUARD") == "off":
        _emit_permission("allow")
        return

    try:
        data = json.loads(sys.stdin.read())
    except ValueError:
        _guard_failure("god-mode-guard: malformed hook JSON")
        return

    if not isinstance(data, dict):
        _guard_failure("god-mode-guard: hook input must be an object")
        return

    try:
        event = _cursor_event(data)
    except ValueError as exc:
        _guard_failure(f"god-mode-guard: {exc}")
        return
    if event is None:
        _emit_permission("allow")
        return

    if not GODMODE.is_file():
        _guard_failure("god-mode-guard: vendored godmode.py missing")
        return

    proc = _run_guard_subprocess(event)
    if proc is None:
        return

    explicit, reason = _parse_guard_deny(proc)
    if explicit:
        _emit_permission("deny", reason)
        return
    if not proc.returncode:
        _emit_permission("allow")
        return

    _guard_failure(f"god-mode-guard: unexpected guard exit {proc.returncode}")


if __name__ == "__main__":
    main()
