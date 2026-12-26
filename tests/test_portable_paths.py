"""Regression tests for the path guard and LaunchAgent installation."""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "scripts/check-personal-paths.sh"
RENDERER = ROOT / "scripts/render_launchagent.py"
SYNC = "media-streaming/scripts/sync-launchagents.sh"
MEDIA_LABEL = "com.speedybee.media.renamer"
SYNC_LABEL = "com.speedybee.sync-launchagents"
MEDIA_TEMPLATE = Path(f"media-streaming/launchd/{MEDIA_LABEL}.plist")
SYNC_TEMPLATE = Path(f"launch-agents/{SYNC_LABEL}.plist")
SUSPENSION_DIR = Path(".local/state/sync-launchagents/gaming-mode.suspended")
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
        (self.repo / "shared-link").symlink_to(MAC_HOME_PREFIX + "Shared/public")
        (self.repo / "paths").write_text(
            "/Users/Shared/public\n$HOME/dev\n~/dev\n@HOME@/dev\n"
            + MAC_HOME_PREFIX
            + "$user/path\n"
            + f'"{MAC_HOME_PREFIX}Shared"\n'
            + json.dumps({"command": f'"{MAC_HOME_PREFIX}Shared"'})
        )
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        self.assertEqual(self.scan().returncode, 0)
        self.assertEqual(self.scan("--cached").returncode, 0)


class MoleExclusionTests(unittest.TestCase):
    def test_portable_whitelist_is_expanded_before_validation(self) -> None:
        mole = ROOT / "configs/.config/mole"
        # Isolate the loader; never source the cleanup entry point.
        source = (mole / "bin/clean.sh").read_text()
        start = source.index("declare -a WHITELIST_PATTERNS")
        loader = source[start : source.index("# Section tracking", start)]
        whitelist = (mole / "whitelist").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "Test Home & Data"
            target = home / ".config/mole/whitelist"
            target.parent.mkdir(parents=True)
            target.write_text(whitelist)
            result = subprocess.run(
                [
                    "bash",
                    "-c",
                    "set -eu\nFINDER_METADATA_SENTINEL=test\n"
                    + loader
                    + 'printf "%s\\n" "${WHITELIST_PATTERNS[@]}"',
                ],
                env={"HOME": str(home), "PATH": os.environ["PATH"]},
                capture_output=True,
                text=True,
                check=True,
            )
        parsed = result.stdout.splitlines()
        self.assertIn(str(home / "Library/Logs"), parsed)
        self.assertIn(str(home / "Library/Maintenance/bin"), parsed)
        self.assertEqual(
            parsed,
            [
                str(home / line[2:])
                for line in whitelist.splitlines()
                if line.startswith("~/")
            ],
        )


class LaunchAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.workspace = Path(scratch.name)
        self.home = self.workspace / "Test Home & <local>"
        self.repo = self.workspace / "Checkout's & <dev>"
        self.renderer = self.repo / RENDERER.relative_to(ROOT)
        self.renderer.parent.mkdir(parents=True)
        shutil.copyfile(RENDERER, self.renderer)
        self.bin = self.workspace / "bin"
        self.bin.mkdir()
        self.actions = self.workspace / "actions"
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "ACTIONS_LOG": str(self.actions),
        }
        self.env.pop("REPO_ROOT", None)

    def mock(self, name: str, program: str) -> None:
        path = self.bin / name
        path.write_text(program)
        path.chmod(0o755)

    def render(self, template: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(self.renderer), str(template)],
            capture_output=True,
            env=self.env,
            check=False,
        )

    def test_active_templates_render_paths_and_keep_launchd_argument_boundaries(
        self,
    ) -> None:
        directories = (
            "launch-agents",
            "media-streaming/launchd",
            "maintenance/launchd",
            "macos",
        )
        for directory in directories:
            for template in (ROOT / directory).glob("*.plist"):
                with self.subTest(template=template.name):
                    local_template = self.repo / template.relative_to(ROOT)
                    local_template.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(template, local_template)
                    result = self.render(local_template)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    plist = plistlib.loads(result.stdout)
                    self.assertEqual(plist["Label"], template.stem)
                    self.assertNotIn(b"@HOME@", result.stdout)
                    self.assertNotIn(b"@REPO_ROOT@", result.stdout)
                    self.assertTrue(
                        plist["StandardOutPath"].startswith(str(self.home) + "/")
                    )
                    if directory == "maintenance/launchd":
                        self.assertEqual(
                            plist["EnvironmentVariables"]["HOME"], str(self.home)
                        )
                    if template.stem == MEDIA_LABEL:
                        self.assertEqual(
                            plist["ProgramArguments"],
                            [
                                "/bin/bash",
                                str(
                                    self.repo.resolve()
                                    / "media-streaming/scripts/rename-media.sh"
                                ),
                                "--watch",
                                "--auto-upload",
                            ],
                        )

    def test_unknown_placeholder_fails_without_emitting_a_plist(self) -> None:
        template = self.repo / "launch-agents/example.plist"
        template.parent.mkdir()
        template.write_bytes(
            plistlib.dumps({"Label": template.stem, "Program": "@TYPO@/script"})
        )
        result = self.render(template)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"@TYPO@", result.stderr)

    def test_renderer_rejects_invalid_plist_roots_and_mismatched_labels(self) -> None:
        template = self.repo / "launch-agents/example.plist"
        template.parent.mkdir()
        for data in ([], {"Label": "other"}):
            with self.subTest(data=data):
                template.write_bytes(plistlib.dumps(data))
                result = self.render(template)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"Label must match", result.stderr)

    def test_dictionary_keys_and_values_are_expanded(self) -> None:
        template = self.repo / "launch-agents/example.plist"
        template.parent.mkdir()
        template.write_bytes(
            plistlib.dumps(
                {"Label": template.stem, "Paths": {"@HOME@/tmp": "@REPO_ROOT@/bin"}}
            )
        )
        result = self.render(template)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            plistlib.loads(result.stdout)["Paths"],
            {str(self.home / "tmp"): str(self.repo.resolve() / "bin")},
        )

    def test_unknown_tokens_are_rejected_in_keys_and_values(self) -> None:
        template = self.repo / "launch-agents/example.plist"
        template.parent.mkdir()
        for token in ("@home@", "@HOME_2@", "@home-path@"):
            for entry in ({token: "literal"}, {"literal": token}):
                with self.subTest(entry=entry):
                    template.write_bytes(
                        plistlib.dumps({"Label": template.stem, "Paths": entry})
                    )
                    result = self.render(template)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(token.encode(), result.stderr)

    def test_expanded_keys_cannot_collide(self) -> None:
        template = self.repo / "launch-agents/example.plist"
        template.parent.mkdir()
        data = {
            "Label": template.stem,
            "Paths": {"@HOME@": "first", str(self.home): "second"},
        }
        template.write_bytes(plistlib.dumps(data))
        result = self.render(template)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"duplicate dictionary key", result.stderr)

    def test_substituted_paths_with_at_signs_are_literal(self) -> None:
        self.repo = self.repo.rename(self.workspace / "checkout@work@local")
        self.renderer = self.repo / RENDERER.relative_to(ROOT)
        template = self.repo / "launch-agents/example.plist"
        template.parent.mkdir()
        template.write_bytes(
            plistlib.dumps(
                {"Label": template.stem, "Paths": {"@HOME@": "@REPO_ROOT@/app"}}
            )
        )
        self.env["HOME"] = str(self.home / "@REPO_ROOT@")
        result = self.render(template)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            plistlib.loads(result.stdout)["Paths"],
            {self.env["HOME"]: str(self.repo.resolve() / "app")},
        )

    def test_renderer_rejects_templates_outside_the_checkout(self) -> None:
        outside = self.workspace / "outside.plist"
        outside.write_bytes(
            plistlib.dumps({"Label": outside.stem, "Program": "/bin/id"})
        )
        link = self.repo / "launch-agents/outside.plist"
        link.parent.mkdir()
        link.symlink_to(outside)
        linked_dir = self.repo / "macos"
        linked_dir.symlink_to(self.workspace, target_is_directory=True)
        traversal = link.parent / "../../outside.plist"
        for path in (outside, traversal, link, linked_dir / outside.name):
            with self.subTest(path=path):
                result = self.render(path)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertIn(b"active template directory", result.stderr)

    def test_maintenance_renders_only_into_the_users_launchagents_directory(
        self,
    ) -> None:
        maintenance = self.repo / "maintenance"
        (maintenance / "bin").mkdir(parents=True)
        (maintenance / "bin/health_check.sh").write_text("#!/bin/bash\nexit 0\n")
        launchd = maintenance / "launchd"
        launchd.mkdir()
        templates = {}
        for path in (ROOT / "maintenance/launchd").glob("*.plist"):
            templates[path.name] = path.read_bytes()
            (launchd / path.name).write_bytes(templates[path.name])
        shutil.copyfile(ROOT / "maintenance/install.sh", maintenance / "install.sh")
        self.mock("launchctl", "#!/bin/sh\nexit 0\n")

        result = subprocess.run(
            ["bash", str(maintenance / "install.sh")],
            capture_output=True,
            env=self.env,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, original in templates.items():
            with self.subTest(template=name):
                self.assertEqual((launchd / name).read_bytes(), original)
                installed = self.home / "Library/LaunchAgents" / name
                plist = plistlib.loads(installed.read_bytes())
                self.assertEqual(plist["EnvironmentVariables"]["HOME"], str(self.home))
                self.assertTrue(
                    plist["ProgramArguments"][1].startswith(
                        str(self.home) + "/Library/Maintenance/bin/"
                    )
                )

    def test_maintenance_rejects_restored_paths_before_touching_live_jobs(self) -> None:
        source = Path("maintenance/launchd/com.abhimehrotra.maint.brew.plist")
        template = self.repo / source
        template.parent.mkdir(parents=True)
        installer = self.repo / "maintenance/install.sh"
        shutil.copyfile(ROOT / "maintenance/install.sh", installer)
        installed = self.installed_plist(source)
        installed.parent.mkdir(parents=True)
        installed.write_text("working agent")
        self.mock("launchctl", '#!/bin/sh\necho "$1" >> "$ACTIONS_LOG"\n')
        for field in (
            "ProgramArguments",
            "StandardOutPath",
            "StandardErrorPath",
            "HOME",
            "MAINTENANCE_HOME",
            "PATH",
        ):
            with self.subTest(field=field):
                data = plistlib.loads((ROOT / source).read_bytes())
                if field == "ProgramArguments":
                    data[field][1] = "/retired/bin/brew_maintenance.sh"
                elif field in {"HOME", "MAINTENANCE_HOME", "PATH"}:
                    data["EnvironmentVariables"][field] = "/retired"
                else:
                    data[field] = "/retired/log"
                template.write_bytes(plistlib.dumps(data))
                result = subprocess.run(
                    ["bash", str(installer)],
                    capture_output=True,
                    env=self.env,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"maintenance template", result.stderr)
                self.assertEqual(installed.read_text(), "working agent")
                self.assertFalse(self.actions.exists())

    def prepare_sync(self, *templates: Path, loaded: str = "") -> None:
        for path in (Path(SYNC), *templates):
            destination = self.repo / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, destination)
        (self.bin / "sync-launchagents").symlink_to(self.repo / SYNC)
        self.env["MOCK_LOADED"] = loaded
        self.mock("uname", "#!/bin/sh\necho Darwin\n")
        self.mock("xattr", "#!/bin/sh\nexit 0\n")
        self.mock(
            "launchctl",
            '#!/bin/sh\ncase "$1" in\n'
            '  print) [ "${2##*/}" = "$MOCK_LOADED" ]; exit $?;;\n'
            "  list) exit 0;;\n"
            'esac\nprintf "%s %s %s\\n" "$1" "$2" "${3:-}" >> "$ACTIONS_LOG"\n',
        )
        self.mock(
            "plutil",
            f"#!{sys.executable}\n"
            "import plistlib, sys\n"
            "with open(sys.argv[-1], 'rb') as stream:\n"
            "    plist = plistlib.load(stream)\n"
            "if sys.argv[1] == '-extract':\n"
            "    print(plist['Label'])\n",
        )

    def sync(self, *args: str, expected_rc: int = 0) -> subprocess.CompletedProcess:
        result = subprocess.run(
            ["bash", str(self.bin / "sync-launchagents"), *args],
            capture_output=True,
            env=self.env,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, expected_rc, result.stderr)
        return result

    def installed_plist(self, template: Path) -> Path:
        return self.home / "Library/LaunchAgents" / template.name

    def gaming_mode(
        self, *args: str, expected_rc: int = 0
    ) -> subprocess.CompletedProcess:
        result = subprocess.run(
            ["bash", str(ROOT / "media-streaming/scripts/gaming-mode.sh"), *args],
            capture_output=True,
            env=self.env,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, expected_rc, result.stderr)
        return result

    def test_sync_dry_run_and_redeployment_from_symlinked_command(self) -> None:
        self.prepare_sync(MEDIA_TEMPLATE, loaded=MEDIA_LABEL)
        self.sync("--dry-run", MEDIA_LABEL)
        self.assertFalse(self.home.exists())
        self.assertFalse(self.actions.exists())

        installed = self.installed_plist(MEDIA_TEMPLATE)
        installed.parent.mkdir(parents=True)
        installed.symlink_to(self.repo / MEDIA_TEMPLATE)
        self.sync(MEDIA_LABEL)
        self.assertFalse(installed.is_symlink())
        self.assertEqual(
            installed.read_bytes(), self.render(self.repo / MEDIA_TEMPLATE).stdout
        )
        calls = self.actions.read_text()
        self.assertIn("bootstrap ", calls)

        result = self.sync(MEDIA_LABEL)
        self.assertIn("unchanged", result.stdout)
        self.assertEqual(self.actions.read_text(), calls)

    def test_scoped_sync_preserves_full_inventory(self) -> None:
        self.prepare_sync(MEDIA_TEMPLATE, SYNC_TEMPLATE)
        self.sync()
        manifest = self.home / SUSPENSION_DIR.parent / "manifest.tsv"
        inventory = manifest.read_text()
        self.assertIn(SYNC_LABEL, inventory)
        self.assertIn(MEDIA_LABEL, inventory)
        for scope in (MEDIA_LABEL, "--media-only"):
            with self.subTest(scope=scope):
                self.sync(scope)
                self.assertEqual(manifest.read_text(), inventory)

    def test_secops_attempts_later_phases_on_failure(self) -> None:
        labels = [f"com.speedybee.secops.phase{i}" for i in range(1, 4)]
        # Leave phase 1 missing. The two independent jobs must still install.
        self.prepare_sync(
            *(Path(f"launch-agents/{label}.plist") for label in labels[1:])
        )
        installer = self.repo / "secops/install.sh"
        installer.parent.mkdir()
        shutil.copyfile(ROOT / "secops/install.sh", installer)
        result = subprocess.run(
            ["bash", str(installer)],
            capture_output=True,
            env=self.env,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(labels[0], result.stderr)
        for label in labels[1:]:
            self.assertIn(f"{label}.plist", self.actions.read_text())

    def test_prune_does_not_replace_or_stop_the_login_agent(self) -> None:
        self.prepare_sync(SYNC_TEMPLATE, MEDIA_TEMPLATE, loaded=SYNC_LABEL)
        installed = self.installed_plist(SYNC_TEMPLATE)
        installed.parent.mkdir(parents=True)
        installed.write_text("old login plist\n")

        self.sync("--prune")
        self.assertEqual(installed.read_text(), "old login plist\n")
        self.assertNotIn(SYNC_LABEL, self.actions.read_text())
        self.assertTrue(self.installed_plist(MEDIA_TEMPLATE).is_file())
        self.assertIn(f"{MEDIA_LABEL}.plist", self.actions.read_text())

        (self.repo / SYNC_TEMPLATE).unlink()
        self.sync("--prune")
        self.assertTrue(installed.exists())
        self.assertNotIn(SYNC_LABEL, self.actions.read_text())

    def test_changed_media_plist_is_updated_without_resuming_suspended_stack(
        self,
    ) -> None:
        self.prepare_sync(MEDIA_TEMPLATE)
        installed = self.installed_plist(MEDIA_TEMPLATE)
        installed.parent.mkdir(parents=True)
        installed.write_text("old media plist\n")
        self.gaming_mode("on")

        preview = self.sync("--dry-run", MEDIA_LABEL)
        self.assertIn("without bootstrapping", preview.stdout)
        self.assertEqual(installed.read_text(), "old media plist\n")

        self.sync(MEDIA_LABEL)
        self.assertEqual(
            installed.read_bytes(), self.render(self.repo / MEDIA_TEMPLATE).stdout
        )
        self.assertFalse(self.actions.exists())

        self.sync("--force", MEDIA_LABEL)
        self.assertIn("bootstrap ", self.actions.read_text())
        self.gaming_mode("off")
        self.assertFalse((self.home / SUSPENSION_DIR).exists())

    def test_migrate_legacy_suspension_before_first_sync(self) -> None:
        server = MEDIA_TEMPLATE.with_name("com.speedybee.media.server.plist")
        self.prepare_sync(MEDIA_TEMPLATE, server)
        for template in (MEDIA_TEMPLATE, server):
            installed = self.installed_plist(template)
            installed.parent.mkdir(parents=True, exist_ok=True)
            installed.write_bytes(plistlib.dumps({"Label": template.stem}))

        marker = self.home / SUSPENSION_DIR
        self.assertFalse(marker.exists())
        preview = self.sync("--dry-run", "--preserve-suspension")
        self.assertEqual(preview.stdout.count("without bootstrapping"), 2)
        self.assertFalse(marker.exists())
        self.sync("--preserve-suspension", "--media-only")
        self.assertTrue(marker.is_dir())
        for template in (MEDIA_TEMPLATE, server):
            self.assertEqual(
                self.installed_plist(template).read_bytes(),
                self.render(self.repo / template).stdout,
            )
        self.sync("--prune")  # Subsequent login sync has no migration flag.
        self.assertFalse(self.actions.exists())

    def test_restore_refuses_legacy_link_until_migrated(self) -> None:
        server = MEDIA_TEMPLATE.with_name("com.speedybee.media.server.plist")
        self.prepare_sync(server)
        installed = self.installed_plist(server)
        installed.parent.mkdir(parents=True)
        installed.symlink_to(self.repo / server)

        result = self.gaming_mode("off", expected_rc=1)
        self.assertIn("--media-only --preserve-suspension", result.stderr)
        self.assertFalse(self.actions.exists())
        self.assertTrue(installed.is_symlink())

        self.sync("--media-only", "--preserve-suspension")
        self.assertFalse(installed.is_symlink())
        self.assertEqual(installed.read_bytes(), self.render(self.repo / server).stdout)
        self.assertFalse(self.actions.exists())
        self.gaming_mode("off")
        self.assertEqual(
            self.actions.read_text().strip(), f"bootstrap gui/{os.getuid()} {installed}"
        )
        self.assertFalse((self.home / SUSPENSION_DIR).exists())

    def test_toggle_preflights_all_links_before_clearing_suspension(self) -> None:
        server = MEDIA_TEMPLATE.with_name("com.speedybee.media.server.plist")
        self.prepare_sync(server)
        self.gaming_mode("on")
        self.sync("--media-only")
        # The server would start before the renamer in restore order.
        self.installed_plist(MEDIA_TEMPLATE).symlink_to(self.repo / MEDIA_TEMPLATE)
        self.gaming_mode(expected_rc=1)
        self.assertTrue((self.home / SUSPENSION_DIR).is_dir())
        self.assertFalse(self.actions.exists())

    def test_migration_rejects_conflicting_options(self) -> None:
        self.prepare_sync(MEDIA_TEMPLATE)
        for flag in ("--force", "--status"):
            result = self.sync("--preserve-suspension", flag, expected_rc=2)
            self.assertIn("cannot be combined", result.stderr)
        self.assertFalse(self.home.exists())
        self.assertFalse(self.actions.exists())

    def test_toggle_suspends_jobs_reloaded_at_login_despite_marker(self) -> None:
        self.prepare_sync(MEDIA_TEMPLATE)
        self.gaming_mode("on")
        self.sync(MEDIA_LABEL)
        self.assertTrue((self.home / SUSPENSION_DIR).is_dir())
        self.env["MOCK_LOADED"] = MEDIA_LABEL  # RunAtLoad after login

        self.gaming_mode()
        calls = self.actions.read_text().split()
        self.assertEqual(calls, ["bootout", f"gui/{os.getuid()}/{MEDIA_LABEL}"])
        self.assertTrue((self.home / SUSPENSION_DIR).is_dir())

        self.env["MOCK_LOADED"] = ""
        self.gaming_mode()
        self.assertIn("bootstrap ", self.actions.read_text())
        self.assertFalse((self.home / SUSPENSION_DIR).exists())

    def test_failed_first_bootstrap_can_be_retried_without_force(self) -> None:
        self.prepare_sync(MEDIA_TEMPLATE)
        self.mock(
            "launchctl",
            '#!/bin/sh\ncase "$1" in\n'
            "  print) exit 1;;\n"
            "  list) exit 0;;\n"
            'esac\nprintf "%s\\n" "$1" >> "$ACTIONS_LOG"\n'
            '[ "${MOCK_FAIL:-0}" = "0" ]\n',
        )
        self.env["MOCK_FAIL"] = "1"
        self.sync(MEDIA_LABEL, expected_rc=1)
        self.assertTrue(self.installed_plist(MEDIA_TEMPLATE).exists())
        first_calls = self.actions.read_text().count("bootstrap\n")
        self.assertGreater(first_calls, 0)

        self.env["MOCK_FAIL"] = "0"
        self.sync(MEDIA_LABEL)
        self.assertEqual(self.actions.read_text().count("bootstrap\n"), first_calls + 1)
