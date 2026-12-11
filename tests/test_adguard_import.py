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
            ("# This is a comment", 1, "denylist", True, None),
            ("  # Indented comment", 2, "allowlist", True, None),
            ("example.com", 1, "denylist", True, None),
            (
                "example",
                1,
                "denylist",
                False,
                "Line 1: Invalid domain format - 'example'",
            ),
            (
                "@@example.com",
                2,
                "denylist",
                False,
                "Line 2: Invalid domain format - '@@example.com'",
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


class TestCountLineTypes(unittest.TestCase):

    def _assert_stats_and_issues(self, stats, issues, expected_issues):
        self.assertEqual(stats["total"], 6)
        self.assertEqual(stats["comments"], 1)
        self.assertEqual(stats["empty"], 1)
        self.assertEqual(stats["valid"], 2)
        self.assertEqual(stats["invalid"], 2)

        self.assertEqual(len(issues), len(expected_issues))
        for i, expected_issue in enumerate(expected_issues):
            self.assertEqual(issues[i], expected_issue)

    def test_denylist_counts(self):
        lines = [
            "# Header comment",
            "",
            "example.com",
            "test.com",
            "invalid_domain",
            "@@not-allowed.com",
        ]
        stats, issues = test_adguard_import.count_line_types(lines, "denylist")

        expected_issues = [
            "Line 5: Invalid domain format - 'invalid_domain'",
            "Line 6: Invalid domain format - '@@not-allowed.com'",
        ]
        self._assert_stats_and_issues(stats, issues, expected_issues)

    def test_allowlist_counts(self):
        lines = [
            "# Allowlist header",
            "   \n",
            "example.com",
            "test.com",
            "@@example.com",
            "@@invalid",
        ]
        stats, issues = test_adguard_import.count_line_types(lines, "allowlist")

        expected_issues = [
            "Line 5: Invalid allowlist format - '@@example.com'",
            "Line 6: Invalid allowlist format - '@@invalid'",
        ]
        self._assert_stats_and_issues(stats, issues, expected_issues)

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
        (self.directory / "Consolidated-Denylist.txt").write_text(
            "tracker.example\n", encoding="utf-8"
        )
        (self.directory / "Consolidated-Allowlist.txt").write_text(
            "@@legacy.example\n", encoding="utf-8"
        )

    def _run_verifier(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script_path)],
            cwd=self.directory,
            env={"ADGUARD_LISTS_DIR": str(self.directory), "PYTHONUTF8": "1"},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def _assert_not_ready(self) -> None:
        result = self._run_verifier()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("ALL FILES READY FOR IMPORT", result.stdout)
        self.assertIn(self.fixed.name, result.stdout)

    def test_missing_fixed_allowlist_is_not_ready(self) -> None:
        self._assert_not_ready()

    def test_invalid_or_empty_fixed_allowlist_is_not_ready(self) -> None:
        for content in (
            b"@@legacy.example\n",
            b"https://invalid.example\n",
            b"# Empty\n",
            b"\xff",
        ):
            with self.subTest(content=content):
                self.fixed.write_bytes(content)
                self._assert_not_ready()

    def test_plain_domain_allowlist_is_ready(self) -> None:
        self.fixed.write_text("# Source list\nallowed.example\n", encoding="utf-8")
        result = self._run_verifier()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("ALL FILES READY FOR IMPORT", result.stdout)
        self.assertIn(f"Import {self.fixed.name}", result.stdout)

    def test_empty_denylist_is_not_ready(self) -> None:
        self.fixed.write_text("allowed.example\n", encoding="utf-8")
        (self.directory / "Consolidated-Denylist.txt").write_text("", encoding="utf-8")
        self._assert_not_ready()


if __name__ == "__main__":
    unittest.main()
