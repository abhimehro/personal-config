# sync-launchagents

Stow-style deployer for the LaunchAgent plists under this repo. Replaces the
previous symlink approach with **real file copies** in
`~/Library/LaunchAgents/`, eliminating Mole's "orphan/stale login item" false
positives and `launchctl bootstrap` EIO 5 errors caused by dangling symlinks.

## Source-of-truth directories

The script discovers `*.plist` files under:

- `~/dev/personal-config/media-streaming/launchd/`
- `~/dev/personal-config/launch-agents/`

## Destination

- `~/Library/LaunchAgents/` (real files, mode 644)

## Upgrading while Gaming Mode is on

If you paused the stack with an older `gaming-mode on`, make this your **first
sync after updating**, before running `setup.sh` or logging out (the login
agent syncs automatically). Run from the checkout root:

```bash
media-streaming/scripts/sync-launchagents.sh --media-only --preserve-suspension
```

This records the suspension and refreshes the plists without starting unloaded
Gaming Mode jobs. Later syncs respect the marker until `gaming-mode off`.
Both `gaming-mode off` and the restore toggle refuse to start **any** job
while a media plist is still a symlink, including a broken link. The command
above replaces legacy links with rendered files. After it succeeds, run
`gaming-mode off` when you want to resume.

Use `--dry-run` to preview without recording anything. Do not use the migration
flag to retry a failed install: normal sync retries missing jobs automatically.
The flag cannot be combined with `--force` or `--status`.

## Quick start

```bash
# Sync everything (idempotent, checksum-driven)
sync-launchagents

# Preview without writes or launchctl mutations
sync-launchagents --dry-run --verbose

# Force redeploy even when checksums match (e.g. after macOS upgrade)
sync-launchagents --force

# Only sync a single label
sync-launchagents com.speedybee.media.server

# Print current loaded state
sync-launchagents --status

# Also remove com.speedybee.* plists in dest that no longer exist in repo
sync-launchagents --prune
```

The script is symlinked at `~/.local/bin/sync-launchagents` so it's on `$PATH`.
It resolves the checkout through that symlink. After moving the checkout,
update the symlink and run the sync manually once. `--media-only` restricts the
sync to `media-streaming/launchd/` and cannot be combined with `--prune`.
Because the login job itself uses `--prune`, prune runs leave its plist alone
and record the installed checksum as `skip-login` in the full inventory.
To update it after changing the template, run
`sync-launchagents com.speedybee.sync-launchagents` manually without `--prune`.

## What it does per plist

1. Render `@HOME@` and `@REPO_ROOT@` into concrete paths with Python 3, then
   validate the result with `plutil -lint`. Invalid templates are skipped.
2. Compare the rendered plist's SHA-256 checksum against the destination file.
3. If different (or destination is a symlink/missing):
   - `launchctl bootout gui/$UID/<label>` then wait for the label to clear.
   - Copy the rendered plist to the destination (mode 644).
   - `launchctl bootstrap gui/$UID <plist>`. If it fails, remove the stale
     label and retry once. Report a second failure without changing the
     operator's persistent disable override, even with `--force`.
4. A full sync writes `~/.local/state/sync-launchagents/manifest.tsv` for
   diff tracking. Single-label and `--media-only` installs leave that inventory
   unchanged.

The sync targets launchd labels rather than killing processes by command-line
pattern. A pattern can match unrelated jobs, especially when paths contain
regex characters. If a surviving process still causes bootstrap to report
`EIO 5` after the retry, inspect that specific label and its logs instead of
terminating every process that references the script.

`gaming-mode on` records suspension so a normal sync can refresh the plist
files without loading paused jobs. The marker does not prevent launchd from
starting `RunAtLoad` jobs at login. The default `gaming-mode` toggle checks
live registrations: it suspends the stack if any job is loaded, otherwise it
restores the stack.
`gaming-mode off` clears the marker and loads the refreshed files;
`sync-launchagents --force` explicitly bypasses suspension for that sync.

Edit the templates rather than installed copies. Use separate
`ProgramArguments` entries for the executable and its arguments, so paths
containing spaces are not interpreted as shell commands.

## Why not symlinks?

- Mole's `clean_orphaned_app_data` and `show_user_launch_agent_hint_notice` flag
  broken symlinks as "stale login items" and remove them.
- `launchctl bootstrap` occasionally errors with `5: Input/output error` when
  handed a freshly re-pointed symlink.
- Real file copies survive `mo purge`, Time Machine restores, and most macOS
  upgrades.
- The git-tracked plists in this repo remain the canonical source. Edits flow
  `repo → sync-launchagents → ~/Library/LaunchAgents/`.

## Workflow

Whenever you edit a plist in the repo:

```bash
$EDITOR ~/dev/personal-config/media-streaming/launchd/com.speedybee.media.server.plist
sync-launchagents          # detects checksum diff, reloads only that one
```

## Mole interaction

`~/.config/mole/whitelist` already protects:

- `~/Library/LaunchAgents/com.speedybee.*.plist`
- `~/Library/LaunchAgents/com.abhimehrotra.*.plist`
- `~/dev/personal-config/**`
- `~/Library/Logs/{alldebrid-sync,media-renamer,media-server,media-server-error}.log*`

Run `mo clean --dry-run` after large repo refactors to verify nothing in this
set appears as a candidate.

## Troubleshooting

| Symptom                                                          | Likely cause                         | Fix                                                                           |
| ---------------------------------------------------------------- | ------------------------------------ | ----------------------------------------------------------------------------- |
| `bootstrap failed for <label>`                                   | Stale or explicitly disabled label   | Check `launchctl print-disabled "gui/$(id -u)"` and the job's logs.            |
| `lint failed`                                                    | Malformed XML                        | `plutil -lint <plist>` to see the line, fix in repo, re-run.                  |
| Destination is still a symlink after sync                        | First-run conversion was interrupted | Re-run with `--force`.                                                        |
| Stale `com.speedybee.foo.plist` in dest after removing from repo | Orphan not auto-pruned               | `sync-launchagents --prune`.                                                  |

## Scheduling (optional)

If you want sync-on-login (e.g. after a Mole sweep), add a LaunchAgent that
calls this script with `RunAtLoad`. Keep the agent itself in the repo so it
sync's itself, the chicken-and-egg is fine because launchd will just reload it
next login.
