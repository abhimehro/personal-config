# Destructive automation safety

Phase 1 (portfolio audit GPA-7): approval boundaries, dry-run/preview, and
recovery notes for high-blast-radius automation in this public repo.

## Approval model (existing patterns — do not invent new auth)

| Pattern | Where used | Meaning |
| --- | --- | --- |
| Default dry-run + `--yes` / `--run` | `fix_drafts.sh`, `execute_cleanup.sh`, `google_drive_backup.sh`, media `cleanup-remote` | Preview first; explicit opt-in to mutate |
| `--yes` required | `close_prs.sh`, `close_more.sh` | Hardcoded multi-repo closes |
| `--apply` | `pr_lifecycle_*.py` | Scale GitHub writes; never merges |
| `DRY_RUN=1` env (overrides `config.env`) | `system_cleanup.sh`, `quick_cleanup.sh`, `editor_cleanup.sh` (via `destructive_ops.sh`) | Launchd-safe preview; env wins over `config.env` reset |
| `--dry-run` / `plan` | `sync_all_configs.sh`, `network-mode-manager.sh`, `deploy_maintenance.sh` | Preview home sync / DNS-VPN plan |

## High-blast-radius inventory (summary)

| Area | Entry points | Gate | Recovery |
| --- | --- | --- | --- |
| GitHub merge helper | `fix_drafts.sh` | Default dry-run; `--yes` merges | Merged PRs cannot reopen; recreate branch from merge SHA if deleted |
| GitHub close helpers | `close_prs.sh`, `close_more.sh` | `--dry-run` or `--yes` | `gh pr reopen` |
| Daily/quick cleanup | `maintenance/bin/system_cleanup.sh`, `quick_cleanup.sh` | `DRY_RUN=1` | Time Machine / backups; caches regenerate |
| Manual cleanup | `maintenance/bin/execute_cleanup.sh` | Default dry-run; `--yes` | Caches regenerate |
| Config sync | `scripts/sync_all_configs.sh` | `--dry-run` | `*.backup.<timestamp>` beside targets |
| Network / DNS / VPN | `scripts/network-mode-manager.sh` (+ windscribe/controld helpers) | `--dry-run` / `plan` | Re-apply known-good mode; `network-mode-verify.sh` |
| PR lifecycle scale | `scripts/pr_lifecycle_*.py` | Default dry-run; `--apply` | Ledger CAS is FF-only; docs under `docs/automated-pr-*.md` |
| Media remote delete | `media-streaming/scripts/cleanup-remote` | Default dry-run + typed confirm | Media README |

Full working notes: agent store
`internal/destructive-automation-inventory.md` (audit session).

## Operator checklist

1. Prefer `DRY_RUN=1` / `--dry-run` / `plan` before any live run on a workstation.
2. Do not run root cleanup or network switches from unattended agents without a
   human-approved command line.
3. PR merge at scale stays human/HITL — `fix_drafts.sh` is one-off pairs only;
   lifecycle automation must not gain merge rights.
4. After live network changes: `./scripts/network-mode-manager.sh status` and
   `./scripts/network-mode-verify.sh …`.
5. After sync: `./scripts/verify_all_configs.sh`.

## Public-config scrub notes

| Find | Action |
| --- | --- |
| Personal Gmail in `configs/.gemini/google_accounts.json` | Replaced with placeholder; set the real account locally (file is machine identity, not a secret, but PII in a public repo) |
| `/Users/speedybee` paths in gitconfig/fish | Reported; left in place — this repo is workstation IaC keyed to that home |
| `op://…` vault URIs | Intentional 1Password URI pointers, not credential values |
| Tokens / private keys | No hardcoded matches found in scanned first-party configs |

## Shared helper

`maintenance/lib/destructive_ops.sh` provides:

- `destructive_capture_dry_run_override` / `destructive_restore_dry_run_override`
- `destructive_is_dry_run`
- `destructive_rm_rf` / `destructive_find_delete`
