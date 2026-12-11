# AdGuard List Consolidation

This directory contains consolidated ad-blocking lists for AdGuard macOS,
combining multiple tracker lists into two comprehensive files.

## Files Created

### 1. Consolidated-Denylist.txt

- **Purpose**: Contains all domains that should be blocked
- **Source Lists**: All tracker lists (Microsoft, No SafeSearch, OPPO/Realme,
  Roku, Samsung, TikTok, Vivo, Xiaomi, Amazon, Apple, Badware Hoster, LG webOS,
  Huawei)
- **Format**: One domain per line
- **Usage**: Import as denylist in AdGuard macOS

### 2. Consolidated-Allowlist-Fixed.txt

- **Purpose**: Contains domains that should NOT be blocked
- **Source Lists**: CD-Control-D-Bypass + legitimate entries from
  CD-Most-Abused-TLDs
- **Format**: One plain domain per line
- **Usage**: Import into AdGuard for Mac's domain allowlist

### 3. Consolidated-Allowlist.txt

- **Format**: Legacy filter-rule-style output (`@@domain.com`)
- **Usage**: Not for import into the macOS domain allowlist

### 4. Python Scripts

- **create_consolidated_lists.py**: Complete consolidation script
- **extract_domains.py**: Simple domain extraction utility
- **consolidate_adblock_lists.py**: Alternative consolidation approach
- **fix-allowlist-format.py**: Plain-domain macOS allowlist generator

## How to Use

### For AdGuard macOS:

Generate the files first using the commands under **For Complete
Consolidation** below.

1. **Import Denylist**:
   - Open AdGuard for macOS
   - Go to Preferences > Filters
   - Click "Custom Filters" tab
   - Click "Add filter" → "Add a custom filter"
   - Name: "Comprehensive Tracker Denylist"
   - Import `Consolidated-Denylist.txt`

2. **Import Allowlist**:
   - In [AdGuard for Mac's settings](https://adguard.com/en/support/adguard_for_mac/settings_and_configuration/add_website_to_exclusions.html),
     go to General → Edit Allowlist.
   - Import `Consolidated-Allowlist-Fixed.txt`. Do not import
     `Consolidated-Allowlist.txt` into the domain allowlist.

### For Complete Consolidation:

From the repository root, copy the bundled Control D snapshots into a fresh
temporary directory. Generate and verify the import files there so the
checked-in lists are not overwritten:

```bash
ADGUARD_LISTS_DIR="$(mktemp -d)" &&
  export ADGUARD_LISTS_DIR &&
  cp adguard/adblocking/CD-*.json "$ADGUARD_LISTS_DIR/" &&
  python3 adguard/scripts/create_consolidated_lists.py &&
  python3 adguard/scripts/fix-allowlist-format.py &&
  python3 adguard/scripts/test-adguard-import.py &&
  printf 'Lists are in %s\n' "$ADGUARD_LISTS_DIR"
```

To use your own exports instead, set `ADGUARD_LISTS_DIR` to a directory that
already contains them and run the three Python commands.

This will create:

- `Consolidated-Denylist.txt` (complete)
- `Consolidated-Allowlist-Fixed.txt` (plain domains for macOS allowlist import)
- `Consolidated-Allowlist.txt` (legacy `@@` format, not a domain allowlist)
- `Consolidated-Denylist.json` (JSON reference)
- `Consolidated-Allowlist.json` (JSON reference)

All generators use the same validation for Control D input. Files that cannot
be read or parsed, or lack a top-level `rules` array, are skipped. Within an
array, invalid entries are skipped without discarding valid neighbors. An entry
must be an object with a `PK` containing a dotted ASCII hostname (up to 253
characters; labels up to 63 characters). Punycode domains are accepted; URLs,
IP literals, whitespace, wildcard patterns, and AdGuard rule syntax are not.
Where a script filters by action, it requires an integer `action.do` of
`0` for block or `1` for allow, not a boolean or string.
The tracker-only paths in `consolidate_adblock_lists.py` and `extract_domains.py`
continue to accept valid domains without checking their action.

Check the output counts and warnings before importing. If source files are
missing or malformed, the generated lists may be incomplete or empty.

## Important Notes

⚠️ **AdGuard macOS Limitation**: The macOS app only supports importing one
denylist and one allowlist. Importing additional lists will override existing
ones.

📊 **Domain Counts**: Counts depend on the input files. The bundled snapshots
currently yield 4,943 denylist domains and 1,334 allowlist domains.

🔧 **Customization**: You can modify the Python scripts to exclude specific
tracker lists or add additional filtering criteria.

## Source Lists Included

### Denylist Sources:

- CD-Microsoft-Tracker.json
- CD-No-Safesearch-Support.json
- CD-OPPO_Realme-Tracker.json
- CD-Roku-Tracker.json
- CD-Samsung-Tracker.json
- CD-Tiktok-Tracker---aggressive.json
- CD-Vivo-Tracker.json
- CD-Xiaomi-Tracker.json
- CD-Amazon-Tracker.json
- CD-Apple-Tracker.json
- CD-Badware-Hoster.json
- CD-LG-webOS-Tracker.json
- CD-Huawei-Tracker.json

### Allowlist Sources:

- CD-Control-D-Bypass.json (all entries with `"do": 1`)
- CD-Most-Abused-TLDs.json (entries with `"do": 1`)

### Attribution and license assumptions

The `CD-*.json` files in [`adblocking/`](../adblocking/) are snapshots in
[Control D's Custom Rules format](https://docs.controld.com/docs/custom-rules).
The tracker, No SafeSearch, Badware Hoster, and Most Abused TLDs snapshots
correspond to lists published by [HaGeZi DNS Blocklists for Control D](https://github.com/hagezi/dns-blocklists/tree/main/controld).
Their exact upstream revisions aren't recorded here. HaGeZi publishes its lists
under [GPL-3.0](https://github.com/hagezi/dns-blocklists/blob/main/LICENSE);
assume those terms apply to the matching snapshots and to data derived from
them in the consolidated text and JSON files.

The provenance and license of the complete `CD-Control-D-Bypass.json` export
aren't verified. Control D compatibility alone does not identify a list's
author or grant redistribution rights. Don't assume the repository's MIT
license covers source list data or generated lists. Before redistributing a
consolidated file, verify the terms of each contributing snapshot, retain the
applicable attribution and license notices, and document the files and
transformation used to generate it.

## File Structure

```
$ADGUARD_LISTS_DIR/
├── Consolidated-Denylist.txt          # Main denylist for AdGuard
├── Consolidated-Allowlist-Fixed.txt   # Plain-domain allowlist for AdGuard
├── Consolidated-Allowlist.txt         # Legacy @@ output
└── [Original tracker files]           # Source JSON files
```

## Next Steps

1. **Test the Configuration**: After importing both lists, test your AdGuard
   setup to ensure proper functionality
2. **Monitor Performance**: Large lists may impact performance; monitor system
   resources
3. **Regular Updates**: Consider setting up automated updates for the source
   lists
4. **Backup**: Keep backups of your consolidated lists before making changes

## Troubleshooting

- **Import Issues**: Ensure file encoding is UTF-8
- **Performance**: If experiencing slowdowns, consider reducing list size
- **False Positives**: Add legitimate domains to the allowlist
- **Missing Blocks**: Verify denylist is properly imported and enabled

## Support

For issues with the consolidation process or AdGuard configuration, refer to:

- AdGuard documentation: https://adguard.com/en/support.html
- AdGuard community forums: https://forum.adguard.com/
