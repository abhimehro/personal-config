"""Regression tests for Mole exclusion loading without running cleanup."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MoleExclusionTests(unittest.TestCase):
    def test_sync_installs_absolute_rules_for_an_independent_mole(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "Test Home & Data"
            repo = Path(tmp) / "checkout"
            source = repo / "configs/.config/mole"
            source.mkdir(parents=True)
            for name in ("whitelist", "purge_paths", "whitelist_optimize"):
                shutil.copyfile(ROOT / "configs/.config/mole" / name, source / name)
            template = (source / "whitelist").read_text()
            installed = home / ".config/mole/whitelist"
            command = ["bash", str(ROOT / "scripts/sync_all_configs.sh")]
            env = {
                "HOME": str(home),
                "PATH": os.environ["PATH"],
                "REPO_ROOT": str(repo),
            }
            subprocess.run(
                [*command, "--dry-run"], env=env, capture_output=True, check=True
            )
            self.assertFalse(home.exists())

            installed.parent.mkdir(parents=True)
            installed.symlink_to(source / "whitelist")
            subprocess.run(command, env=env, capture_output=True, check=True)
            self.assertFalse(installed.is_symlink())
            self.assertEqual((source / "whitelist").read_text(), template)
            # The separately installed loader must not have to expand any rule.
            rules = [
                line
                for line in installed.read_text().splitlines()
                if line and not line.startswith("#")
            ]
            self.assertIn(str(home / "Library/Logs"), rules)
            self.assertIn(str(home / "Library/Maintenance/bin"), rules)
            self.assertEqual(
                rules,
                [
                    str(home / line[2:])
                    for line in template.splitlines()
                    if line.startswith("~/")
                ],
            )
            for name in ("purge_paths", "whitelist_optimize"):
                self.assertEqual(
                    (installed.parent / name).read_bytes(), (source / name).read_bytes()
                )

            installed.write_text("previous local rules\n")
            subprocess.run(command, env=env, capture_output=True, check=True)
            inode = installed.stat().st_ino
            # Mole rejects double slashes: a trailing slash must not change any rule.
            env["HOME"] += "/"
            subprocess.run(command, env=env, capture_output=True, check=True)
            self.assertEqual(installed.stat().st_ino, inode)
            backups = list(installed.parent.glob("whitelist.backup.*"))
            self.assertEqual(
                [path.read_text() for path in backups], ["previous local rules\n"]
            )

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
