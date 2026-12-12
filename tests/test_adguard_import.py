import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Load the script dynamically because it has hyphens in its name
project_root = Path(__file__).resolve().parent.parent
script_path = project_root / "adguard" / "scripts" / "test-adguard-import.py"

spec = importlib.util.spec_from_file_location(
    "adguard.scripts.adguard_script_test", script_path
)
test_adguard_import = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = test_adguard_import
spec.loader.exec_module(test_adguard_import)


class TestValidateLine(unittest.TestCase):

    def test_validate_line_cases(self):
        test_cases = [
            # (line, line_num, file_type, expected_valid, expected_msg)
            ("", 1, "denylist", True, None),
            ("   \n", 2, "allowlist", True, None),
            ("! This is a comment", 1, "denylist", True, None),
            ("  # Indented comment", 2, "allowlist", True, None),
            ("||example.com^", 1, "denylist", True, None),
            (
                "example.com",
                1,
                "denylist",
                False,
                "Line 1: Invalid denylist format - 'example.com'",
            ),
            (
                "@@example.com",
                2,
                "denylist",
                False,
                "Line 2: Invalid denylist format - '@@example.com'",
            ),
            ("example.com", 1, "allowlist", True, None),
            (
                "@@example.com",
                1,
                "allowlist",
                False,
                "Line 1: Invalid allowlist format - '@@example.com'",
            ),
            (
                "@@example",
                2,
                "allowlist",
                False,
                "Line 2: Invalid allowlist format - '@@example'",
            ),
            (
                "example.com",
                1,
                "unknown_type",
                False,
                "Line 1: Unknown format - 'example.com'",
            ),
        ]

        for line, line_num, file_type, exp_valid, exp_msg in test_cases:
            with self.subTest(line=line, file_type=file_type):
                is_valid, msg = test_adguard_import.validate_line(
                    line, line_num, file_type
                )
                self.assertEqual(is_valid, exp_valid)
                self.assertEqual(msg, exp_msg)

    def test_strict_rule_format_rejects_surrounding_whitespace(self) -> None:
        cases = [
            (" ||example.com^\n", "denylist"),
            ("||example.com^ \n", "denylist"),
            (" example.com\n", "allowlist"),
            ("example.com \n", "allowlist"),
        ]
        for line, file_type in cases:
            with self.subTest(line=line, file_type=file_type):
                valid, _ = test_adguard_import.validate_line(line, 1, file_type)
                self.assertFalse(valid)


class TestCountLineTypes(unittest.TestCase):
    def test_filter_comment_separator_does_not_allow_directives(self) -> None:
        lines = ["!\n", "!#include https://invalid.example/other.txt\n"]
        stats, issues = test_adguard_import.count_line_types(lines, "denylist")
        self.assertEqual(stats["comments"], 1)
        self.assertEqual(stats["invalid"], 1)
        self.assertEqual(
            issues,
            [
                "Line 2: Invalid denylist format - '!#include https://invalid.example/other.txt'"
            ],
        )

    def test_counts_by_format(self) -> None:
        cases = [
            ("denylist", "! Header", ("||example.com^", "||test.com^")),
            ("allowlist", "# Header", ("example.com", "test.com")),
        ]
        for file_type, comment, rules in cases:
            with self.subTest(file_type=file_type):
                lines = [comment, " \n", *rules, "invalid_domain", "@@not-allowed.com"]
                stats, issues = test_adguard_import.count_line_types(lines, file_type)
                self.assertEqual(
                    stats,
                    {"total": 6, "comments": 1, "empty": 1, "valid": 2, "invalid": 2},
                )
                self.assertEqual(
                    issues,
                    [
                        f"Line 5: Invalid {file_type} format - 'invalid_domain'",
                        f"Line 6: Invalid {file_type} format - '@@not-allowed.com'",
                    ],
                )

    def test_empty_list(self):
        lines = []
        stats, issues = test_adguard_import.count_line_types(lines, "denylist")

        self.assertEqual(stats["total"], 0)
        self.assertEqual(stats["comments"], 0)
        self.assertEqual(stats["empty"], 0)
        self.assertEqual(stats["valid"], 0)
        self.assertEqual(stats["invalid"], 0)
        self.assertEqual(len(issues), 0)


class TestImportReadiness(unittest.TestCase):
    def setUp(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.directory = Path(temp_dir.name)
        self.fixed = self.directory / "Consolidated-Allowlist-Fixed.txt"
        self.filter = self.directory / "Consolidated-Denylist-Filter.txt"
        self.fixed.write_text("# Source list\nallowed.example\n", encoding="utf-8")
        self.filter.write_text("! Source list\n||tracker.example^\n", encoding="utf-8")
        (self.directory / "Consolidated-Denylist.txt").write_text(
            "tracker.example\n", encoding="utf-8"
        )
        (self.directory / "Consolidated-Allowlist.txt").write_text(
            "@@legacy.example\n", encoding="utf-8"
        )

    def _run_verifier(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script_path), *args],
            cwd=self.directory,
            env={"ADGUARD_LISTS_DIR": str(self.directory), "PYTHONUTF8": "1"},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def _assert_readiness(self, ready: bool, *, denylist_only: bool = False) -> None:
        args = ("--denylist-only",) if denylist_only else ()
        result = self._run_verifier(*args)
        self.assertEqual(result.returncode, 0 if ready else 1, result.stdout)
        self.assertEqual("ALL FILES READY FOR IMPORT" in result.stdout, ready)
        self.assertEqual(
            f"Import {self.fixed.name}" in result.stdout, ready and not denylist_only
        )
        self.assertEqual(f"Import {self.filter.name}" in result.stdout, ready)
        self.assertEqual(self.fixed.name in result.stdout, not denylist_only)
        self.assertIn(self.filter.name, result.stdout)

    def test_missing_fixed_allowlist_is_not_ready(self) -> None:
        self.fixed.unlink()
        self._assert_readiness(False)

    def test_legacy_denylist_does_not_replace_missing_filter(self) -> None:
        self.filter.unlink()
        self._assert_readiness(False)

    def _assert_invalid_contents(self, path: Path, cases: tuple[bytes, ...]) -> None:
        for content in cases:
            with self.subTest(content=content):
                path.write_bytes(content)
                self._assert_readiness(False)

    def test_invalid_or_empty_fixed_allowlist_is_not_ready(self) -> None:
        self._assert_invalid_contents(
            self.fixed,
            (
                b"@@legacy.example\n",
                b"https://invalid.example\n",
                b"# Empty\n",
                b"\xff",
            ),
        )

    def test_anchored_filter_and_plain_allowlist_are_ready(self) -> None:
        self._assert_readiness(True)

    def test_denylist_only_does_not_require_website_exclusions(self) -> None:
        self.fixed.write_text("# No website exclusions\n", encoding="utf-8")
        self._assert_readiness(True, denylist_only=True)

    def test_denylist_only_still_rejects_unanchored_filters(self) -> None:
        self.filter.write_text("tracker.example\n", encoding="utf-8")
        self._assert_readiness(False, denylist_only=True)

    def test_unanchored_or_empty_filter_is_not_ready(self) -> None:
        self._assert_invalid_contents(
            self.filter,
            (
                b"",
                b"tracker.example\n",
                b"||tracker.example\n",
                b"||tracker.example^\n!#include https://invalid.example/other.txt\n",
            ),
        )


if __name__ == "__main__":
    unittest.main()
