#!/usr/bin/env python3
"""
AdGuard List Consolidation Script.

This script consolidates literal domains from selected exports:
1. Denylist - Tracker domains
2. Allowlist - Selected bypass rules and permitted domains

Usage: python3 consolidate_adblock_lists.py --input-dir <input_dir> --output-dir <output_dir>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

if __package__:
    from .controld_rules import (
        extract_domains_from_rules,
        load_json_file,
        rules_from_data,
    )
else:
    from controld_rules import (
        extract_domains_from_rules,
        load_json_file,
        rules_from_data,
    )

logger = logging.getLogger(__name__)


def process_tracker_files(base_dir: Path, tracker_files: list[str]) -> set[str]:
    """Process tracker files to create denylist domains."""
    print("\n📋 Creating Denylist...")
    denylist_domains = set()

    for filename in tracker_files:
        filepath = base_dir / filename
        if filepath.exists():
            print(f"  Processing: {filename}")
            rules = rules_from_data(load_json_file(filepath), filepath)
            domains = extract_domains_from_rules(rules, source=filepath)
            denylist_domains.update(domains)
            print(f"    Added {len(domains)} domains")
        else:
            print(f"  ⚠️  File not found: {filename}")

    print(f"\n✅ Denylist total domains: {len(denylist_domains)}")
    return denylist_domains


def extract_allowlist_from_file(filepath: Path, description: str) -> set[str]:
    """Extract allowlist domains from a file with do: 1 rules."""
    if not filepath.exists():
        return set()

    print(f"  Processing: {filepath.name}")
    rules = rules_from_data(load_json_file(filepath), filepath)
    domains = set(extract_domains_from_rules(rules, action_filter=1, source=filepath))
    print(f"    Added {len(domains)} {description}")
    return domains


def process_allowlist_files(base_dir):
    """Process allowlist files (Control D Bypass + legitimate TLDs)."""
    print("\n📋 Creating Allowlist...")
    allowlist_domains = set()

    # Add Control D Bypass rules
    bypass_file = base_dir / "CD-Control-D-Bypass.json"
    allowlist_domains.update(extract_allowlist_from_file(bypass_file, "bypass domains"))

    # Add legitimate TLDs
    tlds_file = base_dir / "CD-Most-Abused-TLDs.json"
    allowlist_domains.update(
        extract_allowlist_from_file(tlds_file, "legitimate TLD domains")
    )

    print(f"\n✅ Allowlist total domains: {len(allowlist_domains)}")
    return allowlist_domains


def create_json_structure(domains, group_name, action_do):
    """Create JSON structure for domain lists."""
    return {
        "group": {"group": group_name, "action": {"do": action_do, "status": 1}},
        "rules": [
            {"PK": domain, "action": {"do": action_do, "status": 1}}
            for domain in sorted(domains)
        ],
    }


def write_json_files(output_dir, denylist_domains, allowlist_domains):
    """Write JSON formatted list files."""
    print("\n💾 Creating consolidated files...")

    denylist_json = create_json_structure(
        denylist_domains, "Comprehensive Tracker Denylist", 0
    )
    allowlist_json = create_json_structure(
        allowlist_domains, "Comprehensive Allowlist", 1
    )

    denylist_path = output_dir / "Consolidated-Denylist.json"
    allowlist_path = output_dir / "Consolidated-Allowlist.json"

    with open(denylist_path, "w", encoding="utf-8") as f:
        json.dump(denylist_json, f, indent=2, ensure_ascii=False)

    with open(allowlist_path, "w", encoding="utf-8") as f:
        json.dump(allowlist_json, f, indent=2, ensure_ascii=False)

    print(f"✅ Created: {denylist_path}")
    print(f"✅ Created: {allowlist_path}")
    return denylist_path, allowlist_path


def write_text_files(output_dir, denylist_domains, allowlist_domains):
    """Write text formatted list files for AdGuard."""
    print("\n📄 Creating simple text versions for AdGuard...")

    denylist_txt_path = output_dir / "Consolidated-Denylist.txt"
    with open(denylist_txt_path, "w", encoding="utf-8") as f:
        if denylist_domains:
            # ⚡ Bolt Optimization: Use join() for faster batched string writing instead of looping f.write()
            f.write("\n".join(sorted(denylist_domains)) + "\n")

    allowlist_txt_path = output_dir / "Consolidated-Allowlist.txt"
    with open(allowlist_txt_path, "w", encoding="utf-8") as f:
        if allowlist_domains:
            # ⚡ Bolt Optimization: Use join() for faster batched string writing instead of looping f.write()
            f.write(
                "\n".join(f"@@{domain}" for domain in sorted(allowlist_domains)) + "\n"
            )

    print(f"✅ Created: {denylist_txt_path}")
    print(f"✅ Created: {allowlist_txt_path}")
    return denylist_txt_path, allowlist_txt_path


def print_summary(
    denylist_domains: set[str], allowlist_domains: set[str], output_dir: Path
) -> None:
    """Print consolidation summary."""
    print("\n" + "=" * 50)
    print("🎉 CONSOLIDATION COMPLETE!")
    print("=" * 50)
    print(f"📊 Denylist: {len(denylist_domains):,} domains")
    print(f"📊 Allowlist: {len(allowlist_domains):,} domains")
    print(
        f"📊 Total processed: {len(denylist_domains) + len(allowlist_domains):,} domains"
    )

    print(f"\n📁 Files created in {output_dir}:")
    print("  • Consolidated-Denylist.json (JSON format)")
    print("  • Consolidated-Allowlist.json (JSON format)")
    print("  • Consolidated-Denylist.txt (Legacy plain domains, not a Custom Filter)")
    print("  • Consolidated-Allowlist.txt (Legacy @@ format, not a domain allowlist)")

    print("\n🚀 Next steps:")
    print(
        "  1. Use create_consolidated_lists.py to generate the anchored Custom Filter"
    )
    print("  2. Optional: use fix-allowlist-format.py on the source JSON directory")
    print(
        "     to generate candidate website exclusions. Review them before importing."
    )
    print("  3. Test your configuration to ensure proper functionality")


def run_consolidation(input_dir, output_dir):
    """Execute the core logic of consolidating tracker and allowlist files."""
    tracker_files = [
        "CD-Microsoft-Tracker.json",
        "CD-No-Safesearch-Support.json",
        "CD-OPPO_Realme-Tracker.json",
        "CD-Roku-Tracker.json",
        "CD-Samsung-Tracker.json",
        "CD-Tiktok-Tracker---aggressive.json",
        "CD-Vivo-Tracker.json",
        "CD-Xiaomi-Tracker.json",
        "CD-Amazon-Tracker.json",
        "CD-Apple-Tracker.json",
        "CD-Badware-Hoster.json",
        "CD-LG-webOS-Tracker.json",
        "CD-Huawei-Tracker.json",
    ]

    print("🔍 Consolidating Ad-Blocking Lists...")
    print(f"Input Directory: {input_dir}")
    print(f"Output Directory: {output_dir}")
    print("=" * 50)

    # Process files
    denylist_domains = process_tracker_files(input_dir, tracker_files)
    allowlist_domains = process_allowlist_files(input_dir)

    # Write output files
    write_json_files(output_dir, denylist_domains, allowlist_domains)
    write_text_files(output_dir, denylist_domains, allowlist_domains)

    # Print summary
    print_summary(denylist_domains, allowlist_domains, output_dir)


def main() -> None:
    """Run consolidation with the requested input and output directories."""
    parser = argparse.ArgumentParser(description="Consolidate AdGuard blocklists.")
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("."),
        help="Directory containing input JSON files (default: current directory)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("."),
        help="Directory to write output files (default: current directory)",
    )

    args = parser.parse_args()

    input_dir = args.input_dir.resolve()
    output_dir = args.output_dir.resolve()

    if not input_dir.exists() or not input_dir.is_dir():
        print(
            f"Error: Input directory '{input_dir}' does not exist or is not a directory."
        )
        sys.exit(1)

    if not output_dir.exists():
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            logger.error(
                "Could not create output directory '%s': %s", output_dir, error
            )
            sys.exit(1)

    run_consolidation(input_dir, output_dir)


if __name__ == "__main__":
    main()
