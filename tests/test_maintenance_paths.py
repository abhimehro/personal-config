"""Exercise maintenance path handling without touching live agents or packages."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MaintenancePathTests(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.repo = Path(workspace.name)
        self.home = self.repo / "Work Drive" / "home"
        self.bin = self.repo / "mocks"
        self.bin.mkdir()
        self.calls = self.repo / "calls"
        self.env = {
            "CDPATH": ".",
            "HOME": str(self.home),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "SHELL": "/bin/bash",
            "TMPDIR": str(self.repo),
            "CALLS": str(self.calls),
        }

    def mock(self, name: str, command: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{command}\n")
        path.chmod(0o755)

    def test_missing_full_backup_template_keeps_current_schedule(self) -> None:
        missing = "com.abhimehrotra.maint.googledrivebackup.full.plist"
        installed = self.home / "Library/LaunchAgents" / missing
        installed.parent.mkdir(parents=True)
        installed.write_text("working schedule")
        self.mock("launchctl", 'echo "$1" >> "$CALLS"')
        templates = self.repo / "maintenance/launchd"
        templates.mkdir(parents=True)
        for path in (ROOT / "maintenance/launchd").glob("*.plist"):
            if path.name != missing:
                shutil.copyfile(path, templates / path.name)
        (self.repo / "scripts").mkdir()
        for name in ("maintenance/install.sh", "scripts/render_launchagent.py"):
            shutil.copyfile(ROOT / name, self.repo / name)

        result = subprocess.run(
            ["bash", "maintenance/install.sh"],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(missing, result.stderr)
        self.assertFalse(self.calls.exists())
        self.assertEqual(installed.read_text(), "working schedule")
        self.assertFalse((self.home / "Library/Maintenance").exists())

    def test_node_scans_both_complete_roots_with_spaces_in_home(self) -> None:
        roots = [self.home / "Documents/dev", self.home / "RProjects"]
        for root in roots:
            root.mkdir(parents=True)
        for tool in ("node", "npm", "timeout", "terminal-notifier"):
            self.mock(tool, "exit 0")
        # Record each root, returning no cleanup candidates.
        self.mock("find", 'echo "$1" >> "$CALLS"')
        config = self.repo / "conf/config.env"
        config.parent.mkdir()
        config.write_text(
            (ROOT / "maintenance/conf/config.env").read_text() + "\nDRY_RUN=1\n"
        )
        script = self.repo / "bin/node_maintenance.sh"
        script.parent.mkdir()
        shutil.copyfile(ROOT / "maintenance/bin/node_maintenance.sh", script)
        subprocess.run(
            ["bash", str(script)],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            check=True,
        )
        self.assertEqual(self.calls.read_text().splitlines(), [str(p) for p in roots])
