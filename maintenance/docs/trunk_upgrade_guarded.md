# Guarded Trunk Upgrade Previews

`trunk upgrade` bumps every enabled linter to its latest release, including
versions held back on purpose. Repositories still on `trunk-io/plugins`
**v1.11.0** must pin `pinact` at **4.1.1** because pinact v5 rejects the
single-dash `-format` flag that v1.11.0 passes via `pinact_run.py`
(verified 2026-11-03: pinact 5.0.2 errors `unknown flag: -format`). Repositories
upgraded to `trunk-io/plugins` **v1.12.0** pass `--format` and accept pinact 5.x.

## The preview-only script

`maintenance/bin/trunk_upgrade_guarded.sh` delegates to
`maintenance/bin/repo_maintenance_guard.py trunk`, serialized under
`~/.local/state/repo-maintenance/writer.lock`. It is **preview-only**: it never
mutates `.trunk/trunk.yaml`, prunes caches, moves branches, stages changes,
commits, or pushes.

```bash
# Preview all clean top-level ~/dev repos with a .trunk/trunk.yaml
maintenance/bin/trunk_upgrade_guarded.sh

# Preview specific clean repos
maintenance/bin/trunk_upgrade_guarded.sh ~/dev/ctrld-sync ~/dev/personal-config
```

Per repo, the guard:

1. Checks host admission (`pressure`, load, disk, swap, competing processes).
2. Requires an independent, symlink-free, clean checkout with a tracked
   `.trunk/trunk.yaml` (dirty checkouts are skipped with exit `3`).
3. Runs `trunk upgrade --dry-run --no-progress`.
4. Verifies checkout state is unchanged afterward and logs only version tags.

Exit codes: `0` all previews verified, `3` incomplete batch (one or more repos
dirty or failed), `75` temporary hold (busy, pressure, competing process, or
deadline).

Log: `~/Library/Logs/maintenance/trunk_upgrade_guarded.log`

## Applying upgrades and lifting the pin

Review the preview output and run upgrades manually per repo. Only remove the
`pinact@4.1.1` pin after bumping the repo's `trunk-io/plugins` ref to
`v1.12.0` (which emits `--format`) and verifying `trunk check` passes with
pinact 5.x.

## Related

- `.trunk/trunk.yaml` carries the inline `PINACT-PIN` comment next to the
  enabled linter entry.
- `maintenance/bin/gitnexus_auto_sync_once.sh` runs the guarded daily mirror
  sync under the same `writer.lock`.
