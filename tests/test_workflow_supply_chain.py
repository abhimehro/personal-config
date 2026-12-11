"""Supply-chain contracts for checked-in Actions workflows and installers."""

import os
import re
import subprocess
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

GITHUB = Path(__file__).resolve().parents[1] / ".github"
ARCHIVE = GITHUB / "aw" / "archive"


def _installer(tool: str) -> str:
    action = yaml.safe_load(
        (GITHUB / "actions" / f"setup-{tool}" / "action.yml").read_text(
            encoding="utf-8"
        )
    )
    return next(
        step["run"]
        for step in action["runs"]["steps"]
        if step["name"].startswith("Install ")
    )


def _artifact_upload_steps(path: Path) -> Iterator[dict[str, Any]]:
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    for job in workflow["jobs"].values():
        yield from (
            step
            for step in job.get("steps", [])
            if step.get("uses", "").startswith("actions/upload-artifact@")
        )


class TestWorkflowSupplyChain(unittest.TestCase):
    def test_artifact_uploads_set_retention(self) -> None:
        for path in sorted((GITHUB / "workflows").glob("*.yml")):
            for step in _artifact_upload_steps(path):
                with self.subTest(path=path.name, step=step.get("name")):
                    self.assertGreater(step["with"].get("retention-days", 0), 0)

    def test_archived_github_mcp_configs_match_source_digest(self) -> None:
        for path in sorted(ARCHIVE.glob("*.lock.yml")):
            with self.subTest(path=path.name):
                source = path.with_suffix("").with_suffix(".md")
                frontmatter = yaml.safe_load(
                    source.read_text(encoding="utf-8").split("---", 2)[1]
                )
                ref = frontmatter["tools"]["github"]["version"]
                self.assertRegex(ref, r"^v[\d.]+@sha256:[0-9a-f]{64}$")
                image_refs = re.findall(
                    r'ghcr\.io/github/github-mcp-server:([^\s"]+)',
                    path.read_text(encoding="utf-8"),
                )
                # Both the predownload step and the MCP config must use the pin.
                self.assertEqual(image_refs, [ref, ref])

    def test_trunk_cli_matches_repo_tool_version(self) -> None:
        trunk_config = yaml.safe_load(
            (GITHUB.parent / ".trunk" / "trunk.yaml").read_text(encoding="utf-8")
        )
        self.assertIn(f'version="{trunk_config["cli"]["version"]}"', _installer("trunk"))

    def test_installers_reject_corruption_before_extracting(self) -> None:
        for tool, extension in (("shellcheck", "xz"), ("trunk", "gz")):
            for restored in (False, True):
                with self.subTest(tool=tool, restored=restored):
                    result, commands, path_updated = self._run_installer(
                        tool, extension, restored, "v0.11.0"
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("FAILED", result.stdout)
                    # Corrupt cache entries trigger a fresh, still-verified download.
                    self.assertEqual(commands, "curl\n")
                    self.assertFalse(path_updated)

    def test_shellcheck_rejects_versions_without_a_pin(self) -> None:
        for version in ("v0.10.0", "latest", "../elsewhere", "v0.11.0; echo nope"):
            with self.subTest(version=version):
                result, commands, path_updated = self._run_installer(
                    "shellcheck", "xz", False, version
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("no SHA-256 pin", result.stdout)
                self.assertEqual(commands, "")
                self.assertFalse(path_updated)

    @staticmethod
    def _run_installer(
        tool: str, extension: str, restored: bool, version: str
    ) -> tuple[subprocess.CompletedProcess[str], str, bool]:
        with tempfile.TemporaryDirectory() as temp_dir:
            home = Path(temp_dir)
            mock_bin = home / "bin"
            mock_bin.mkdir()
            for name, body in {
                "uname": 'case "$1" in -s) echo Linux;; -m) echo x86_64;; esac',
                "curl": 'echo curl >> "$CALLS"; printf tampered > "${@: -1}"',
                "tar": 'echo tar >> "$CALLS"; exit 91',
                "install": 'echo install >> "$CALLS"; exit 92',
            }.items():
                command = mock_bin / name
                command.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
                command.chmod(0o755)
            calls = home / "calls"
            calls.touch()
            github_path = home / "github-path"
            if restored:
                cached = home / ".cache" / "ci-downloads" / f"{tool}.tar.{extension}"
                cached.parent.mkdir(parents=True)
                cached.write_bytes(b"tampered")
            result = subprocess.run(
                ["bash", "-c", _installer(tool)],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
                env={
                    "PATH": f"{mock_bin}{os.pathsep}{os.defpath}",
                    "HOME": str(home),
                    "LC_ALL": "C",
                    "CALLS": str(calls),
                    "GITHUB_PATH": str(github_path),
                    "CACHE_ARCHIVE": "true",
                    "SHELLCHECK_VERSION": version,
                },
            )
            return result, calls.read_text(encoding="utf-8"), github_path.exists()
