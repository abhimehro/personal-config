#!/usr/bin/env python3
"""
AdGuard Import Verification Script.

This script helps verify that your consolidated lists are properly formatted
and ready for AdGuard import.

Usage: python3 test-adguard-import.py
"""

from __future__ import annotations

import os
from pathlib import Path

if __package__:
    from .controld_rules import is_plain_domain
else:
    from controld_rules import is_plain_domain


def validate_line(line: str, line_num: int, file_type: str) -> tuple[bool, str | None]:
    """Validate plain domains in either import file, ignoring blank lines and comments."""
    line = line.rstrip("\r\n")
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return True, None
    if file_type not in {"denylist", "allowlist"}:
        return False, f"Line {line_num}: Unknown format - {line!r}"
    if is_plain_domain(line):
        return True, None
    label = "domain" if file_type == "denylist" else "allowlist"
    return False, f"Line {line_num}: Invalid {label} format - {line!r}"


def count_line_types(lines, file_type):
    """Count and categorize lines, collecting validation issues."""
    stats = {"total": 0, "comments": 0, "empty": 0, "valid": 0, "invalid": 0}
    issues = []

    for i, line in enumerate(lines, 1):
        stats["total"] += 1
        stripped = line.strip()

        if not stripped:
            stats["empty"] += 1
        elif stripped.startswith("#"):
            stats["comments"] += 1
        else:
            is_valid, issue_msg = validate_line(line, i, file_type)
            if is_valid:
                stats["valid"] += 1
            else:
                stats["invalid"] += 1
                issues.append(issue_msg)

    return stats, issues


def print_file_analysis(file_type, stats, issues):
    """Print analysis results for a file."""
    print(f"\n📊 {file_type.upper()} ANALYSIS:")
    print(f"  Total lines: {stats['total']:,}")
    print(f"  Comment lines: {stats['comments']:,}")
    print(f"  Empty lines: {stats['empty']:,}")
    print(f"  Valid domains: {stats['valid']:,}")
    print(f"  Invalid lines: {stats['invalid']:,}")

    if stats["invalid"] > 0:
        print(f"  ⚠️  Issues found: {len(issues)}")
        for issue in issues[:5]:  # Show first 5 issues
            print(f"    {issue}")
        if len(issues) > 5:
            print(f"    ... and {len(issues) - 5} more issues")
    else:
        print("  ✅ All lines are properly formatted!")


def verify_file_format(filepath: Path, file_type: str) -> bool:
    """Verify that the UTF-8 file contains at least one domain and no invalid lines."""
    print(f"\n📋 Checking {file_type}: {filepath.name}")
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            stats, issues = count_line_types(f, file_type)
    except FileNotFoundError:
        print(f"  ❌ File not found: {filepath.name}")
        return False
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

    denylist_path = base_dir / "Consolidated-Denylist.txt"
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
    print(f"  1. Import {denylist_path.name} as a custom filter")
    print(f"  2. Import {allowlist_path.name} in General → Edit Allowlist")
    print("  3. Test your configuration")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
