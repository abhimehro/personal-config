"""Regression tests for spreadsheet formula injection defenses (CWE-1236)."""

import unittest

from spreadsheet_safety import escape_spreadsheet_formula


class TestSpreadsheetSafety(unittest.TestCase):
    def test_escapes_formula_prefixes(self) -> None:
        """Escape formula prefixes, including those after leading whitespace."""
        cases = (
            ("=1+1", "'=1+1"),
            ("+cmd", "'+cmd"),
            ("-2+3", "'-2+3"),
            ("@SUM(A1)", "'@SUM(A1)"),
            ("\tcmd", "'\tcmd"),
            ("\rcmd", "'\rcmd"),
            (" =1+1", "' =1+1"),
            ("  +cmd", "'  +cmd"),
            ("\n=1+1", "'\n=1+1"),
            ("\v=1+1", "'\v=1+1"),
            ("\f=1+1", "'\f=1+1"),
            ("\xa0=1+1", "'\xa0=1+1"),
            ("\u3000=1+1", "'\u3000=1+1"),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(escape_spreadsheet_formula(raw), expected)

    def test_leaves_safe_values_unchanged(self) -> None:
        self.assertEqual(escape_spreadsheet_formula("normal title"), "normal title")
        self.assertEqual(escape_spreadsheet_formula(""), "")
        self.assertEqual(escape_spreadsheet_formula("feature/foo"), "feature/foo")
        # Pipe/percent are markdown table issues, not spreadsheet formula triggers.
        self.assertEqual(escape_spreadsheet_formula("|cmd"), "|cmd")
        self.assertEqual(escape_spreadsheet_formula("%cmd"), "%cmd")

    def test_malicious_pr_title_vector(self) -> None:
        malicious = '=HYPERLINK("http://evil.example","click")'
        escaped = escape_spreadsheet_formula(malicious)
        self.assertTrue(escaped.startswith("'"))
        self.assertIn("HYPERLINK", escaped)


if __name__ == "__main__":
    unittest.main()
