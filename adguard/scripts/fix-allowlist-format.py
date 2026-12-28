#!/usr/bin/env python3
"""
Fix Allowlist Format for AdGuard.

This script converts the allowlist from filter rule format (@@domain.com)
to AdGuard allowlist format (plain domain names).

Usage: python3 fix-allowlist-format.py
"""

from __future__ import annotations

from os import environ
from pathlib import Path

if __package__:
    from .controld_rules import extract_domains_from_file
else:
    from controld_rules import extract_domains_from_file


def extract_allowlist_domains_from_file(filepath: str | Path) -> list[str]:
    """Extract allowlist domains (do: 1) from a JSON file."""
    return extract_domains_from_file(filepath, action_filter=1)


def main() -> None:
    """Generate plain-domain candidates for optional website exclusions."""
    base_dir = Path(environ.get("ADGUARD_LISTS_DIR", Path.home() / "Downloads"))

    print("🔧 Fixing Allowlist Format for AdGuard")
    print("=" * 50)

    allowlist_domains = set()

    # Add Control D Bypass rules (do: 1 = allow)
    bypass_file = base_dir / "CD-Control-D-Bypass.json"
    if bypass_file.exists():
        print("📋 Processing: CD-Control-D-Bypass.json")
        domains = extract_allowlist_domains_from_file(bypass_file)
        allowlist_domains.update(domains)
        print(f"   Added {len(domains)} bypass domains")
    else:
        print("⚠️  CD-Control-D-Bypass.json not found")

    # Add legitimate TLDs from Most Abused TLDs (do: 1 = allow)
    tlds_file = base_dir / "CD-Most-Abused-TLDs.json"
    if tlds_file.exists():
        print("📋 Processing: CD-Most-Abused-TLDs.json")
        domains = extract_allowlist_domains_from_file(tlds_file)
        allowlist_domains.update(domains)
        print(f"   Added {len(domains)} legitimate TLD domains")
    else:
        print("⚠️  CD-Most-Abused-TLDs.json not found")

    print(f"\n✅ Total unique allowlist domains: {len(allowlist_domains)}")

    # Create the corrected allowlist file
    allowlist_path = base_dir / "Consolidated-Allowlist-Fixed.txt"
    with open(allowlist_path, "w", encoding="utf-8") as f:
        f.write("# Consolidated Allowlist for AdGuard macOS\n")
        f.write("# Candidate website exclusions, not request-destination rules\n")
        f.write(
            "# Generated from: CD-Control-D-Bypass and legitimate entries from CD-Most-Abused-TLDs\n"
        )
        f.write(f"# Total domains: {len(allowlist_domains):,}\n\n")

        if allowlist_domains:
            # ⚡ Bolt Optimization: Use join() for faster batched string writing instead of looping f.write()
            f.write("\n".join(sorted(allowlist_domains)) + "\n")

    print(f"✅ Created: {allowlist_path}")
    print(f"📊 File contains {len(allowlist_domains):,} domains")

    print("\n🔧 FORMAT FIXED!")
    print("=" * 50)
    print("❌ Old format: @@domain.com (filter rule format)")
    print("✅ New format: domain.com (allowlist format)")

    print("\n🚀 Next steps:")
    print("  1. Review the candidates and keep any existing exclusions you need.")
    print("  2. Optionally import only the website exclusions you intend to add.")
    print("  3. Leave AdGuard unchanged if there are no exclusions you want to add.")


if __name__ == "__main__":
    main()
