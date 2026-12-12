# AdGuard List Consolidation

These scripts generate AdGuard for Mac import files from the literal-domain
subset of selected Control D exports. They do not convert the full DNS policy.

## Files Created

### 1. Consolidated-Denylist-Filter.txt

- **Purpose**: Blocks requests to selected tracker domains and their subdomains
- **Source Lists**: All tracker lists (Microsoft, No SafeSearch, OPPO/Realme,
  Roku, Samsung, TikTok, Vivo, Xiaomi, Amazon, Apple, Badware Hoster, LG webOS,
  Huawei)
- **Format**: One [domain-anchored rule](https://adguard.com/kb/general/ad-filtering/create-own-filters/#special-characters)
  per line, such as `||tracker.example^`. This matches the target domain, not
  the same text appearing in an unrelated URL's path.
- **Usage**: Import as a Custom Filter in AdGuard for Mac.
  `Consolidated-Denylist.txt` is a legacy plain-domain export, not a Custom Filter.

### 2. Consolidated-Allowlist-Fixed.txt

- **Purpose**: Candidate website exclusions derived from selected allow entries
- **Source Lists**: CD-Control-D-Bypass + legitimate entries from
  CD-Most-Abused-TLDs
- **Format**: One plain domain per line
- **Usage**: Review before importing into AdGuard for Mac's website allowlist.
  Import only domains on which you intend to disable site filtering.

### 3. Consolidated-Allowlist.txt

- **Format**: Legacy filter-rule-style output (`@@domain.com`)
- **Usage**: Not for import into the macOS domain allowlist

### 4. Python Scripts

- **create_consolidated_lists.py**: Generates the anchored Custom Filter and reference lists
- **extract_domains.py**: Simple domain extraction utility
- **consolidate_adblock_lists.py**: Alternative consolidation approach
- **fix-allowlist-format.py**: Plain-domain macOS allowlist generator

## How to Use

### For AdGuard macOS:

Generate the files first using the commands under **Generate and Verify the
Import Files** below.

1. **Import Denylist**:
   - Open AdGuard for macOS
   - Go to Preferences > Filters
   - Click "Custom Filters" tab
   - Click "Add filter" → "Add a custom filter"
   - Name: "Tracker Denylist"
   - Import `Consolidated-Denylist-Filter.txt`.

2. **Import Website Exclusions (Optional)**:
   - In [AdGuard for Mac's settings](https://adguard.com/en/support/adguard_for_mac/settings_and_configuration/add_website_to_exclusions.html),
     go to General → Edit Allowlist.
   - Import `Consolidated-Allowlist-Fixed.txt`. Do not import
     `Consolidated-Allowlist.txt` into the domain allowlist.

   The [macOS website allowlist](https://adguard.com/kb/adguard-for-mac/features/general/#allowlist)
   disables filtering while you visit the listed sites. It does not exempt
   requests to those domains from other sites. For example, an entry for
   `api.diagnostics.office.com` does not override the Custom Filter rule
   `||diagnostics.office.com^` for requests from other sites. Do not replace
   destination bypass rules with this website allowlist.

### Generate and Verify the Import Files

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

For a Custom Filter-only import, skip the allowlist generator and verify only
the anchored filter. This also works with tracker-only exports that contain no
website exclusions:

```bash
python3 adguard/scripts/create_consolidated_lists.py &&
  python3 adguard/scripts/test-adguard-import.py --denylist-only
```

Keep `ADGUARD_LISTS_DIR` set to the input/output directory. When importing
website exclusions as well, run the verifier without `--denylist-only` to
require both files to be nonempty and valid.

This will create:

- `Consolidated-Denylist-Filter.txt` (anchored Custom Filter)
- `Consolidated-Denylist.txt` (legacy plain domains, not a Custom Filter)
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
If `action.status` is present, all generators require the enabled integer
`1`. Disabled and malformed values, including string numbers and `null`, are
skipped. An omitted status does not exclude an otherwise valid rule.
The tracker-only paths in `consolidate_adblock_lists.py` and `extract_domains.py`
do not filter tracker domains by `action.do`.

The generators report skipped-rule counts by source file, including malformed
or disabled entries, non-literal patterns, and entries outside a selected
action. In the bundled snapshots, 436 block entries from Most Abused TLDs are
excluded because that file only supplies the allowlist. Control D Bypass also has 64 wildcard
entries that cannot be represented as plain domains. Those rules are not
translated or replaced.

Check warnings and output counts before replacing an existing configuration.
Missing or malformed sources can produce a smaller subset or an empty list.
The verifier checks file format and nonemptiness, not equivalence to the
original Control D policy.

## Important Notes

⚠️ **Before importing**: Back up existing settings and review both files. The
Custom Filter blocks matching requests, whereas website exclusions turn off
filtering on listed sites during visits.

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

- CD-Control-D-Bypass.json (valid literal domains with `"do": 1`)
- CD-Most-Abused-TLDs.json (valid literal domains with `"do": 1`)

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
├── Consolidated-Denylist-Filter.txt   # Anchored Custom Filter for AdGuard
├── Consolidated-Denylist.txt          # Legacy plain-domain export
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
- **False Positives**: Find the blocked request and matching rule in AdGuard's
  Filtering Log. Narrow or remove that Custom Filter rule, or add a targeted
  request exception in User Rules. Don't use the website allowlist to unblock
  a request destination.
- **Missing Blocks**: Verify denylist is properly imported and enabled

## Support

For issues with the consolidation process or AdGuard configuration, refer to:

- AdGuard documentation: https://adguard.com/en/support.html
- AdGuard community forums: https://forum.adguard.com/
