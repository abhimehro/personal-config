"""Regression tests for the tracked and staged personal-path guard."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).resolve().parents[1] / "scripts/check-personal-paths.sh"
MAC_HOME_PREFIX = "/" + "Users/"


class PersonalPathGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.repo = Path(scratch.name)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)

    def scan(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(CHECKER), *args],
            cwd=cwd or self.repo,
            capture_output=True,
            text=True,
            check=False,
        )

    def commit_index(self) -> None:
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Path Guard Test",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=.git/no-test-hooks",
                "commit",
                "-qm",
                "fixture baseline",
            ],
            cwd=self.repo,
            check=True,
        )

    def test_scans_index_not_unstaged_content_and_reports_only_location(self) -> None:
        notes = self.repo / "notes\n2026.md"
        notes.write_text(MAC_HOME_PREFIX + "sample-user/Library/Logs\n")
        subprocess.run(["git", "add", "--", notes.name], cwd=self.repo, check=True)
        notes.write_text("$HOME/Library/Logs\n")
        self.assertEqual(self.scan().returncode, 0)
        result = self.scan("--cached")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(r"notes\n2026.md", result.stderr)
        self.assertIn(":1:", result.stderr)
        self.assertNotIn("sample-user", result.stderr)

    def test_bare_home_directory_is_rejected(self) -> None:
        home = MAC_HOME_PREFIX + "sample-user"
        (self.repo / "paths.json").write_text(f'{{"root": "{home}"}}\n')
        (self.repo / "paths.txt").write_text(home + "\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        result = self.scan("--cached")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("paths.json:1:", result.stderr)
        self.assertIn("paths.txt:1:", result.stderr)

    def test_escaped_bare_home_directory_is_rejected(self) -> None:
        home = MAC_HOME_PREFIX + "sample-user"
        (self.repo / "hook.json").write_text(json.dumps({"command": f'"{home}"'}))
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        for args in ((), ("--cached",)):
            with self.subTest(args=args):
                result = self.scan(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("hook.json:1:", result.stderr)

    def test_shell_operators_and_case_variants_are_rejected(self) -> None:
        home = MAC_HOME_PREFIX + "sample-user"
        (self.repo / "commands").write_text(
            f"cd {home}&& pwd\nls {home}|sort\ncd {home.lower()}/Library\n"
            f"cd {MAC_HOME_PREFIX}Shared-user\n"
        )
        (self.repo / "link").symlink_to(home.swapcase() + "/Library")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        for args in ((), ("--cached",)):
            with self.subTest(args=args):
                result = self.scan(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                for line in range(1, 5):
                    self.assertIn(f"commands:{line}:", result.stderr)
                self.assertIn("link:1:", result.stderr)

    def test_cached_scan_only_checks_staged_changed_files(self) -> None:
        legacy = self.repo / "legacy[1].md"
        legacy.write_text(MAC_HOME_PREFIX + "sample-user/Library\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.commit_index()
        self.assertEqual(self.scan("--cached").returncode, 0)
        self.assertEqual(self.scan().returncode, 1)

        (self.repo / "clean.md").write_text("$HOME/Library\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.assertEqual(self.scan("--cached").returncode, 0)

        legacy.write_text(MAC_HOME_PREFIX + "sample-user/Library/Logs\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.assertEqual(self.scan("--cached").returncode, 1)

    def test_binary_blobs_are_out_of_scope(self) -> None:
        (self.repo / "fixture.bin").write_bytes(
            b"\x00" + MAC_HOME_PREFIX.encode() + b"sample-user/Library\n"
        )
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.assertEqual(self.scan().returncode, 0)
        self.assertEqual(self.scan("--cached").returncode, 0)

    def test_scans_link_blobs_without_following_them(self) -> None:
        link = self.repo / "linked\nfile"
        link.symlink_to(MAC_HOME_PREFIX + "sample-user/unavailable")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        for args in ((), ("--cached",)):
            result = self.scan(*args)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(r"linked\nfile", result.stderr)
            self.assertIn(":1:", result.stderr)
            self.assertNotIn("sample-user", result.stderr)
        self.commit_index()
        (self.repo / "clean").touch()
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.assertEqual(self.scan("--cached").returncode, 0)

        link.unlink()
        link.symlink_to("local")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        (self.repo / "local").write_text(MAC_HOME_PREFIX + "sample-user/private")
        self.assertEqual(self.scan().returncode, 0)
        link.unlink()
        link.symlink_to(MAC_HOME_PREFIX + "sample-user/unstaged")
        self.assertEqual(self.scan("--cached").returncode, 0)

    def test_partial_commit_uses_the_index_for_only_that_commit(self) -> None:
        clean = self.repo / "clean.md"
        clean.write_text("$HOME/Library\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.commit_index()

        (self.repo / "pending.md").write_text(MAC_HOME_PREFIX + "sample-user/Library\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        clean.write_text("$HOME/Library/Logs\n")
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text(f'#!/usr/bin/env bash\nexec bash "{CHECKER}" --cached\n')
        hook.chmod(0o755)
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Path Guard Test",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=.git/hooks",
                "commit",
                "-qm",
                "partial fixture commit",
                "--only",
                "--",
                clean.name,
            ],
            cwd=self.repo,
            check=True,
        )
        result = self.scan("--cached")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("pending.md:1:", result.stderr)

    def test_archive_has_no_blanket_exemption_and_scan_covers_whole_tree(self) -> None:
        archive = self.repo / "archive"
        archive.mkdir()
        nested = self.repo / "other"
        nested.mkdir()
        (archive / "old.md").write_text(MAC_HOME_PREFIX + "sample_user/docs\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.assertEqual(self.scan("--cached", cwd=nested).returncode, 1)

    def test_shared_directory_and_placeholders_are_not_personal_paths(self) -> None:
        subprocess.run(
            ["git", "config", "grep.column", "true"], cwd=self.repo, check=True
        )
        (self.repo / "shared-link").symlink_to(
            MAC_HOME_PREFIX.upper() + "sHaReD/public"
        )
        (self.repo / "paths").write_text(
            "/Users/Shared/public\n$HOME/dev\n~/dev\n@HOME@/dev\n"
            + f"cd {MAC_HOME_PREFIX.lower()}shared&& pwd\n"
            + MAC_HOME_PREFIX
            + "$user/path\n"
            + f'"{MAC_HOME_PREFIX}Shared"\n'
            + json.dumps({"command": f'"{MAC_HOME_PREFIX}Shared"'})
        )
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.assertEqual(self.scan().returncode, 0)
        self.assertEqual(self.scan("--cached").returncode, 0)
