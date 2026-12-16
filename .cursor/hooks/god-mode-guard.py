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


def _cursor_event(data: dict) -> dict | None:
    name = str(data.get("hook_event_name") or data.get("hookEventName") or "").lower()
    if name == "beforeshellexecution" or (data.get("command") and not data.get("tool_name")):
        cmd = str(data.get("command") or "")
        if cmd:
            return {"toolName": "bash", "toolInput": {"command": cmd}}
    if "beforereadfile" in name:
        path = str(data.get("path") or data.get("file_path") or "")
        if path:
            return {"toolName": "read", "toolInput": {"path": path}}
    tool = str(data.get("tool_name") or data.get("toolName") or "")
    inp = data.get("tool_input") or data.get("toolInput") or data.get("arguments") or {}
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except ValueError:
            inp = {"command": inp}
    if not isinstance(inp, dict):
        inp = {}
    if tool.lower() in ("shell", "bash", "run_terminal_cmd", "terminal"):
        cmd = str(inp.get("command") or inp.get("cmd") or "")
        return {"toolName": "bash", "toolInput": {"command": cmd}}
    if tool.lower() in ("read", "readfile", "tabread"):
        path = str(inp.get("path") or inp.get("file_path") or inp.get("target_file") or "")
        return {"toolName": "read", "toolInput": {"path": path}}
    if tool:
        return {"toolName": tool, "toolInput": inp}
    if data.get("path"):
        return {"toolName": "read", "toolInput": {"path": str(data.get("path"))}}
    return None


def main() -> None:
    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError:
        data = {}

    event = _cursor_event(data)
    if event is None:
        print('{"permission":"allow"}')
        return

    if os.environ.get("GOD_MODE_GUARD") == "off":
        print('{"permission":"allow"}')
        return

    env = os.environ.copy()
    env.setdefault("GOD_MODE_ROOT", str(ROOT))
    proc = subprocess.run(
        [sys.executable, str(GODMODE), "hook", "guard"],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env=env,
        timeout=5,
        check=False,
    )
    if proc.returncode == 2:
        reason = "blocked by grok-god-mode guard"
        try:
            payload = json.loads(proc.stdout)
            reason = str(payload.get("reason") or reason)
        except ValueError:
            if proc.stdout.strip():
                reason = proc.stdout.strip()
        print(json.dumps({"permission": "deny", "agent_message": reason}))
        return

    print('{"permission":"allow"}')


if __name__ == "__main__":
    main()