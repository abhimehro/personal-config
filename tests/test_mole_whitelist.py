"""Regression tests for Mole exclusion loading without running cleanup."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
