"""Supply-chain contracts for checked-in Actions workflows and installers."""

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

GITHUB = Path(__file__).resolve().parents[1] / ".github"
ARCHIVE = GITHUB / "aw" / "archive"
FIXTURE_PROGRAM = b"#!/bin/bash\necho verified-fixture\n"
MOCK_UNAME = 'case "$1" in -s) echo Linux;; -m) echo x86_64;; esac'


def _install_steps(tool: str) -> list[dict[str, Any]]:
    action = yaml.safe_load(
        (GITHUB / "actions" / f"setup-{tool}" / "action.yml").read_text(
            encoding="utf-8"
        )
    )
    return action["runs"]["steps"]


def _installer(tool: str) -> str:
    return next(
        step["run"] for step in _install_steps(tool) if step["name"].startswith("Install ")
    )


def _artifact_upload_steps(path: Path) -> Iterator[dict[str, Any]]:
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    for job in workflow["jobs"].values():
        yield from (
            step
            for step in job.get("steps", [])
            if step.get("uses", "").startswith("actions/upload-artifact@")
        )


def _write_archive(path: Path, member: str) -> str:
    compression = path.suffix.removeprefix(".")
    with tarfile.open(path, f"w:{compression}") as archive:
        entry = tarfile.TarInfo(member)
        entry.size = len(FIXTURE_PROGRAM)
        entry.mode = 0o755
        archive.addfile(entry, io.BytesIO(FIXTURE_PROGRAM))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _mock_tools(home: Path, scripts: dict[str, str]) -> Path:
    bin_dir = home / "bin"
    bin_dir.mkdir()
    for name, script in scripts.items():
        command = bin_dir / name
        command.write_text(f"#!/bin/bash\nset -euo pipefail\n{script}\n", encoding="utf-8")
        command.chmod(0o755)
    return bin_dir


def _run_release_smoke(tool: str, member: str, url: str, extension: str) -> str:
    with tempfile.TemporaryDirectory() as temp_dir:
        home = Path(temp_dir)
        asset = home / f"valid.tar.{extension}"
        digest = _write_archive(asset, member)
        script = re.sub(
            r'(Linux-x86_64\)[^\n]*digest=")[a-f0-9]{64}"',
            rf'\g<1>{digest}"',
            _installer(tool),
        )
        # Check the resolved release URL without hitting a remote service in unit tests.
        mock_bin = _mock_tools(
            home,
            {
                "uname": MOCK_UNAME,
                "curl": '[[ "${@: -3:1}" == "$FIXTURE_URL" ]]\n'
                'cp "$FIXTURE_ASSET" "${@: -1}"',
            },
        )
        result = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
            env={
                "PATH": f"{mock_bin}{os.pathsep}{os.defpath}",
                "HOME": str(home),
                "GITHUB_PATH": str(home / "github-path"),
                "SHELLCHECK_VERSION": "v0.11.0",
                "FIXTURE_URL": url,
                "FIXTURE_ASSET": str(asset),
            },
        )
        return result.stdout


class TestWorkflowSupplyChain(unittest.TestCase):
    def test_orcacode_review_stays_disabled(self) -> None:
        # A top-level SHA does not pin the composite action's dependencies (#2980).
        blocked = re.compile(
            r"\b(?:continuum-ai-corp/orca-code-review[@/]|orcarouter_api_key\b)",
            re.IGNORECASE,
        )
        paths = (
            path
            for directory in ("workflows", "actions")
            for path in (GITHUB / directory).rglob("*")
            if path.suffix in {".yml", ".yaml"}
        )
        for path in sorted(paths):
            # Scan decoded values so YAML quoting works and comments are ignored.
            source = path.read_text(encoding="utf-8")
            for token in yaml.scan(source, Loader=yaml.SafeLoader):
                if isinstance(token, yaml.tokens.ScalarToken) and blocked.search(
                    token.value
                ):
                    self.fail(
                        f"{path}:{token.start_mark.line + 1}: "
                        "OrcaCode Review requires owner review before reuse (#2980)"
                    )

    def test_code_quality_watches_pin_validator_changes(self) -> None:
        path = GITHUB / "workflows/code-quality.yml"
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        paths = workflow["on"]["pull_request"]["paths"]
        self.assertIn(".github/scripts/**", paths)
        self.assertIn(".trunk/trunk.yaml", paths)

    def test_published_recap_tools_are_locked_with_registry_integrity(self) -> None:
        tools = GITHUB / "recap-tools"
        manifest = json.loads((tools / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((tools / "package-lock.json").read_text(encoding="utf-8"))
        packages = lock["packages"]
        self.assertEqual(packages[""]["dependencies"], manifest["dependencies"])
        for name, version in manifest["dependencies"].items():
            self.assertRegex(version, r"^\d+\.\d+\.\d+(?:-linux-x64)?$")
            self.assertEqual(packages[f"node_modules/{name}"]["version"], version)
        for path, package in packages.items():
            if not path:
                continue
            self.assertTrue(package["resolved"].startswith("https://registry.npmjs.org/"))
            self.assertRegex(package["integrity"], r"^sha512-[A-Za-z0-9+/]{86}==$")

    def test_visual_recap_uses_trusted_package_lock(self) -> None:
        workflow = (GITHUB / "workflows/pr-visual-recap.yml").read_text(encoding="utf-8")
        self.assertIn('trusted_ref="refs/remotes/origin/$DEFAULT_BRANCH"', workflow)
        self.assertIn('git show "$trusted_sha:.github/recap-tools/$manifest"', workflow)
        self.assertIn("npm ci --ignore-scripts", workflow)
        self.assertNotRegex(workflow, r"\bnpx\b|\bnpm (?:install|view)\b")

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
        for tool in ("shellcheck", "trunk"):
            with self.subTest(tool=tool):
                result, commands, path_updated = self._run_installer(tool, "v0.11.0")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("FAILED", result.stdout)
                self.assertEqual(commands, "curl\n")
                self.assertFalse(path_updated)

    def test_installers_do_not_unpack_actions_caches(self) -> None:
        for tool in ("shellcheck", "trunk"):
            with self.subTest(tool=tool):
                self.assertFalse(
                    any(
                        step.get("uses", "").startswith(("actions/cache@", "actions/cache/"))
                        for step in _install_steps(tool)
                    )
                )

    def test_shellcheck_installs_verified_download(self) -> None:
        output = _run_release_smoke(
            "shellcheck",
            "shellcheck-v0.11.0/shellcheck",
            "https://github.com/koalaman/shellcheck/releases/download/v0.11.0/"
            "shellcheck-v0.11.0.linux.x86_64.tar.xz",
            "xz",
        )
        self.assertIn("verified-fixture", output)

    def test_trunk_installs_verified_download(self) -> None:
        output = _run_release_smoke(
            "trunk",
            "./trunk",
            "https://trunk.io/releases/1.29.0/trunk-1.29.0-linux-x86_64.tar.gz",
            "gz",
        )
        self.assertIn("verified-fixture", output)

    def test_shellcheck_rejects_versions_without_a_pin(self) -> None:
        for version in ("v0.10.0", "latest", "../elsewhere", "v0.11.0; echo nope"):
            with self.subTest(version=version):
                result, commands, path_updated = self._run_installer("shellcheck", version)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("no SHA-256 pin", result.stdout)
                self.assertEqual(commands, "")
                self.assertFalse(path_updated)

    @staticmethod
    def _run_installer(
        tool: str, version: str
    ) -> tuple[subprocess.CompletedProcess[str], str, bool]:
        with tempfile.TemporaryDirectory() as temp_dir:
            home = Path(temp_dir)
            mock_bin = _mock_tools(
                home,
                {
                    "uname": MOCK_UNAME,
                    "curl": 'echo curl >> "$CALLS"; printf tampered > "${@: -1}"',
                    "tar": 'echo tar >> "$CALLS"; exit 91',
                    "install": 'echo install >> "$CALLS"; exit 92',
                },
            )
            calls = home / "calls"
            calls.touch()
            github_path = home / "github-path"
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
                    "SHELLCHECK_VERSION": version,
                },
            )
            return result, calls.read_text(encoding="utf-8"), github_path.exists()
