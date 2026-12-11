#!/usr/bin/env python3
"""
AdGuard Import Verification Script.

This script helps verify that your consolidated lists are properly formatted
and ready for AdGuard import.

Usage: python3 test-adguard-import.py
"""

from __future__ import annotations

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


def _classify_line(line: str, line_num: int, file_type: str) -> tuple[str, str | None]:
    line = line.rstrip("\r\n")
    stripped = line.strip()
    if not stripped:
        return "empty", None
    if stripped.startswith(_COMMENT_PREFIXES.get(file_type, "#")):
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
    base_dir = Path(os.environ.get("ADGUARD_LISTS_DIR", Path.home() / "Downloads"))

    print("🔍 AdGuard Import Verification")
    print("=" * 50)

    denylist_path = base_dir / CUSTOM_FILTER_FILENAME
    allowlist_path = base_dir / "Consolidated-Allowlist-Fixed.txt"
    denylist_ready = verify_file_format(denylist_path, "denylist")
    allowlist_ready = verify_file_format(allowlist_path, "allowlist")

    # Summary
    print("\n" + "=" * 50)
    print("📊 IMPORT READINESS SUMMARY")
    print("=" * 50)

    if not (denylist_ready and allowlist_ready):
        print("⚠️  ISSUES DETECTED - REVIEW BEFORE IMPORT")
        print("See README-Consolidation.md for regeneration and verification steps.")
        return 1

    print("🎉 ALL FILES READY FOR IMPORT!")
    print(
        "Format check only: review the generators' skipped-rule warnings before importing."
    )
    print(f"  1. Import {denylist_path.name} as a custom filter")
    print(
        f"  2. Import {allowlist_path.name} in General → Edit Allowlist for website exclusions"
    )
    print("     Website exclusions do not exempt third-party request destinations.")
    print("  3. Test your configuration")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
