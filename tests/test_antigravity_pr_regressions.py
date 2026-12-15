"""Focused regression tests for the Antigravity proactive migration."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "configs/antigravity/hooks/proactive-guard.py"
WORKTREE = ROOT / "scripts/proactive-worktree.sh"
CTL = ROOT / "scripts/antigravity-proactive-ctl.sh"
SYNC = ROOT / "scripts/sync_all_configs.sh"


def seed_core_config_targets(repo: Path) -> None:
    """Provide required targets so sync reaches the Antigravity fixtures."""
    for path in (".cursor", ".vscode", "configs/ssh", "configs/.config/fish"):
        (repo / path).mkdir(parents=True, exist_ok=True)
    for path in ("ssh/config", "ssh/agent.toml", ".config/starship.toml"):
        (repo / "configs" / path).touch()


class ProactiveCliRegressions(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = os.environ.copy()
        self.env.update(
            HOME=str(self.home), PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}"
        )
        self.env.pop("BASH_ENV", None)

    def run_script(
        self, script: Path, *args: str | Path
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(script), *map(str, args)],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )

    def test_collision_gate_fails_closed_at_list_limit(self) -> None:
        gh = self.bin / "gh"
        for count, expected in [(99, 0), (100, 5)]:
            with self.subTest(count=count):
                gh.write_text(
                    "#!/bin/sh\nprintf '%s\\n' '"
                    + json.dumps([{"files": [], "changedFiles": 0}] * count)
                    + "'\n"
                )
                gh.chmod(0o755)
                result = self.run_script(
                    WORKTREE,
                    "check-collisions",
                    "--repo",
                    "owner/repo",
                    "--file",
                    "src/x.py",
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected:
                    self.assertIn("100 PR limit", result.stderr)

    def test_collision_gate_requires_complete_files_even_when_other_pr_collides(
        self,
    ) -> None:
        gh = self.bin / "gh"
        data = [
            {"number": 1, "files": [{"path": "src/x.py"}], "changedFiles": 1},
            {"number": 2, "files": [], "changedFiles": 1},
        ]
        gh.write_text("#!/bin/sh\nprintf '%s\\n' '" + json.dumps(data) + "'\n")
        gh.chmod(0o755)
        result = self.run_script(
            WORKTREE, "check-collisions", "--repo", "owner/repo", "--file", "src/x.py"
        )
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("lists 0 of 1", result.stderr)

    def test_missed_audit_preserves_existing_digest(self) -> None:
        reports = self.home / ".gemini/antigravity/proactive-reports"
        reports.mkdir(parents=True)
        digest = reports / "2026-06-01-example.md"
        digest.write_text("existing successful digest\n")
        result = self.run_script(
            CTL, "audit-missed", "--date", "2026-06-01", "--repo", "owner/example"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PRESENT:", result.stdout)
        self.assertEqual(digest.read_text(), "existing successful digest\n")

    def test_sync_links_skills_and_hook_preserves_backups_and_is_idempotent(
        self,
    ) -> None:
        repo = self.root / "repo"
        skills = repo / "configs/antigravity/skills"
        (skills / "proactive-bolt").mkdir(parents=True)
        (skills / "not-a-directory").write_text("ignore")
        hooks = repo / "configs/antigravity/hooks.json"
        hooks.write_text("{}\n")
        config = self.home / ".gemini/config"
        (config / "skills/proactive-bolt").mkdir(parents=True)
        (config / "skills/proactive-bolt/old.txt").write_text("old skill")
        (config / "hooks.json").write_text("old hooks")
        seed_core_config_targets(repo)
        self.env["REPO_ROOT"] = str(repo)
        for _ in range(2):
            result = self.run_script(SYNC)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (config / "skills/proactive-bolt").resolve(),
            (skills / "proactive-bolt").resolve(),
        )
        self.assertEqual((config / "hooks.json").resolve(), hooks.resolve())
        self.assertEqual(
            len(list((config / "skills").glob("proactive-bolt.backup.*"))), 1
        )
        self.assertEqual(
            next((config / "skills").glob("proactive-bolt.backup.*"))
            .joinpath("old.txt")
            .read_text(),
            "old skill",
        )
        self.assertEqual(
            next(config.glob("hooks.json.backup.*")).read_text(), "old hooks"
        )
        self.assertFalse((config / "skills/not-a-directory").exists())
        for name in ("proactive-reports", "worktrees"):
            self.assertEqual(
                (self.home / ".gemini/antigravity" / name).stat().st_mode & 0o777, 0o700
            )

    def test_sync_without_skills_does_not_install_hook(self) -> None:
        repo = self.root / "repo"
        (repo / "configs/antigravity").mkdir(parents=True)
        (repo / "configs/antigravity/hooks.json").write_text("{}")
        seed_core_config_targets(repo)
        self.env["REPO_ROOT"] = str(repo)
        result = self.run_script(SYNC)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / ".gemini/config/hooks.json").exists())

    def test_sync_uses_copy_on_deploy_when_ctl_is_present(self) -> None:
        for script_mode in (0o755, 0o644):
            with self.subTest(script_mode=oct(script_mode)):
                case_root = self.root / f"ctl_{script_mode:o}"
                repo = case_root / "repo"
                home = case_root / "home"
                home.mkdir(parents=True)
                self.stage_sync_sources(repo, script_mode)
                self.env["REPO_ROOT"] = str(repo)
                self.env["HOME"] = str(home)
                try:
                    result = self.run_script(SYNC)
                finally:
                    self.env["HOME"] = str(self.home)
                self.assertEqual(result.returncode, 0, result.stderr)
                config = home / ".gemini/config"
                self.assertFalse((config / "hooks.json").is_symlink())
                self.assertEqual((config / "hooks.json").read_text(), "{}\n")
                self.assertFalse((config / "skills/proactive-bolt").is_symlink())
                self.assertEqual(
                    (config / "skills/proactive-bolt/SKILL.md").read_text(),
                    "# proactive-bolt\n",
                )
                self.assertTrue(
                    (config / "proactive/scripts/proactive-worktree.sh").is_file()
                )
                installed_guard = config / "proactive/hooks/proactive-guard.py"

                self.assertEqual(
                    self.installed_guard_decision(installed_guard, home), "allow"
                )
                # If an installation is partial, still emit an explicit deny.
                installed_guard.with_name("proactive_shell.py").unlink()
                self.assertEqual(
                    self.installed_guard_decision(installed_guard, home), "deny"
                )

    def stage_sync_sources(self, repo: Path, script_mode: int) -> None:
        skills = repo / "configs/antigravity/skills"
        for name in (
            "proactive-sentinel",
            "proactive-bolt",
            "proactive-palette",
            "proactive-code-health",
            "proactive-repo-sweep",
        ):
            (skills / name).mkdir(parents=True)
            (skills / name / "SKILL.md").write_text(f"# {name}\n")
        hook_sources = repo / "configs/antigravity/hooks"
        hook_sources.mkdir(parents=True)
        for src in GUARD.parent.glob("proactive*.py"):
            (hook_sources / src.name).write_text(src.read_text())
        (repo / "configs/antigravity/hooks.json").write_text("{}\n")
        scripts_dir = repo / "scripts"
        scripts_dir.mkdir(parents=True)
        for src in (CTL, WORKTREE):
            dst = scripts_dir / src.name
            dst.write_text(src.read_text())
            dst.chmod(script_mode)
        seed_core_config_targets(repo)

    def installed_guard_decision(self, installed_guard: Path, home: Path) -> str:
        call = {"toolCall": {"name": "run_command", "args": {"CommandLine": "pwd"}}}
        result = subprocess.run(
            [sys.executable, str(installed_guard)],
            input=json.dumps(call),
            env={**self.env, "HOME": str(home)},
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
        return json.loads(result.stdout)["decision"]

    def test_sync_refuses_to_activate_deployed_configs_when_ctl_missing(self) -> None:
        repo = self.root / "repo"
        (repo / "configs/antigravity/skills/proactive-bolt").mkdir(parents=True)
        (repo / "configs/antigravity/skills/proactive-bolt/SKILL.md").write_text(
            "`$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh`\n"
        )
        (repo / "configs/antigravity/hooks.json").write_text(
            '{"proactive-safety-guard":{"command":"python3 \\"$HOME/.gemini/config/proactive/hooks/proactive-guard.py\\""}}\n'
        )
        seed_core_config_targets(repo)
        self.env["REPO_ROOT"] = str(repo)
        result = self.run_script(SYNC)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing required controller", result.stderr)
        self.assertFalse((self.home / ".gemini/config/hooks.json").exists())
        self.assertFalse((self.home / ".gemini/config/skills/proactive-bolt").exists())


if __name__ == "__main__":
    unittest.main()
