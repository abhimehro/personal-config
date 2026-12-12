#!/usr/bin/env python3
"""
AdGuard Import Verification Script.

This script helps verify that your consolidated lists are properly formatted
and ready for AdGuard import.

Usage: python3 test-adguard-import.py
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Iterable
from pathlib import Path

if __package__:
    from .controld_rules import CUSTOM_FILTER_FILENAME, is_plain_domain
else:
    from controld_rules import CUSTOM_FILTER_FILENAME, is_plain_domain


# Accept plain comments, not AdGuard filter preprocessor directives.
_COMMENT_PREFIXES = {"denylist": "! ", "allowlist": "#"}


def _is_anchored_filter_rule(line: str) -> bool:
    domain = line[2:-1]
    return line == f"||{domain}^" and is_plain_domain(domain)


_VALIDATORS = {"denylist": _is_anchored_filter_rule, "allowlist": is_plain_domain}
_IMPORT_FILES = (
    (CUSTOM_FILTER_FILENAME, "denylist", "as a custom filter"),
    (
        "Consolidated-Allowlist-Fixed.txt",
        "allowlist",
        "only after review, as optional website exclusions in General → Edit Allowlist.\n"
        "     Website exclusions do not exempt third-party request destinations.",
    ),
)


def _classify_line(line: str, line_num: int, file_type: str) -> tuple[str, str | None]:
    """Classify a generated line without silently normalizing rule syntax.

    Strip surrounding whitespace only to recognize blank lines and comments.
    Padded rules are invalid because generated files must use the exact format
    the writer produces.
    """
    line = line.rstrip("\r\n")
    stripped = line.strip()
    if not stripped:
        return "empty", None
    comment_prefix = _COMMENT_PREFIXES.get(file_type, "#")
    if stripped == comment_prefix.rstrip() or stripped.startswith(comment_prefix):
        return "comments", None
    validator = _VALIDATORS.get(file_type)
    if validator is None:
        return "invalid", f"Line {line_num}: Unknown format - {line!r}"
    if validator(line):
        return "valid", None
    return "invalid", f"Line {line_num}: Invalid {file_type} format - {line!r}"


def validate_line(line: str, line_num: int, file_type: str) -> tuple[bool, str | None]:
    """Check anchored denylist rules or plain allowlist domains."""
    _, issue = _classify_line(line, line_num, file_type)
    return issue is None, issue


def count_line_types(
    lines: Iterable[str], file_type: str
) -> tuple[dict[str, int], list[str]]:
    """Count and categorize lines, collecting validation issues."""
    stats = {"total": 0, "comments": 0, "empty": 0, "valid": 0, "invalid": 0}
    issues = []

    for i, line in enumerate(lines, 1):
        kind, issue = _classify_line(line, i, file_type)
        stats["total"] += 1
        stats[kind] += 1
        if issue is not None:
            issues.append(issue)

    return stats, issues


def print_file_analysis(
    file_type: str, stats: dict[str, int], issues: list[str]
) -> None:
    """Print analysis results for a file."""
    print(f"\n📊 {file_type.upper()} ANALYSIS:")
    print(f"  Total lines: {stats['total']:,}")
    print(f"  Comment lines: {stats['comments']:,}")
    print(f"  Empty lines: {stats['empty']:,}")
    print(f"  Valid domains: {stats['valid']:,}")
    print(f"  Invalid lines: {stats['invalid']:,}")

    for issue in issues[:5]:
        print(f"    {issue}")


def verify_file_format(filepath: Path, file_type: str) -> bool:
    """Verify that the UTF-8 file contains at least one domain and no invalid lines."""
    print(f"\n📋 Checking {file_type}: {filepath.name}")
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            stats, issues = count_line_types(f, file_type)
    except (OSError, UnicodeDecodeError) as error:
        print(f"  ❌ Error reading {filepath.name} ({type(error).__name__})")
        return False

    print_file_analysis(file_type, stats, issues)
    if not stats["valid"]:
        print(f"  ❌ No valid domains in {filepath.name}")
        return False
    return not issues


def main() -> int:
    """Check the files used by the macOS import walkthrough."""
    parser = argparse.ArgumentParser(description="Verify generated AdGuard lists.")
    parser.add_argument(
        "--denylist-only",
        action="store_true",
        help="Verify only the anchored Custom Filter, not website exclusions.",
    )
    args = parser.parse_args()
    base_dir = Path(os.environ.get("ADGUARD_LISTS_DIR", Path.home() / "Downloads"))

    print("🔍 AdGuard Import Verification")
    selected_files = _IMPORT_FILES[:1] if args.denylist_only else _IMPORT_FILES
    ready = [
        verify_file_format(base_dir / name, file_type)
        for name, file_type, _ in selected_files
    ]

    print("\n📊 IMPORT READINESS SUMMARY")
    if not all(ready):
        print("⚠️  ISSUES DETECTED - REVIEW BEFORE IMPORT")
        print("See README-Consolidation.md for regeneration and verification steps.")
        return 1

    print("🎉 ALL FILES READY FOR IMPORT!")
    print(
        "Format check only: review the generators' skipped-rule warnings before importing."
    )
    for name, _, guidance in selected_files:
        print(f"  • Import {name} {guidance}")
    print("  • Test your configuration")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
