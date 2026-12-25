# 📅 Maintenance Automation Schedule - FINAL

**Updated:** 2026-09-25 (aligned with `maintenance/install.sh`)

**Status:** ✅ Schedule matches install-time LaunchAgents
(`com.abhimehrotra.maint.*`)

## 🕐 Complete Schedule Overview

| Time         | Event                         | Frequency    | Script                           | Description                                                            |
| ------------ | ----------------------------- | ------------ | -------------------------------- | ---------------------------------------------------------------------- |
| **8:30 AM**  | 🏥 System Health Check        | Daily        | `health_check.sh`                | System monitoring, disk space, memory, crash logs                      |
| **8:35 AM**  | 🔍 Service Monitor            | Daily        | `service_monitor.sh`             | Background service and widget-extension monitoring                     |
| **9:00 AM**  | 🧹 System Cleanup             | Daily        | `system_cleanup.sh`              | Cache cleanup, temp files, logs                                        |
| **9:00 AM**  | 📅 Weekly Maintenance         | Monday       | `run_all_maintenance.sh weekly`  | quick cleanup, node, Google Drive, optimizers                          |
| **6:00 AM**  | 📆 Monthly Maintenance        | 1st of month | `run_all_maintenance.sh monthly` | system/editor cleanup, deep cleaner                                    |
| **3:15 AM**  | ☁️ Google Drive (Light)       | Tue–Sun      | (install.sh googledrive light)   | Light Google Drive home backup                                         |
| **4:00 AM**  | ☁️ Google Drive (Full)        | Monday       | (install.sh googledrive full)    | Fuller Google Drive backup                                             |
| **10:00 AM** | 🍺 Homebrew Maintenance       | Daily        | `brew_maintenance.sh`            | Package updates, cask maintenance                                      |
| **10:00 AM** | 🖼️ Screen Capture Nag Remover | Daily        | `screencapture_nag_remover.sh`   | Suppresses recurring macOS screen-recording approval prompts           |
| **12:30 PM** | 🧠 GitNexus Auto Sync         | Daily        | `gitnexus_auto_sync_once.sh`     | One low-priority guarded mirror sync cycle via `repo_maintenance_guard.py`; retries at 2:00 PM and 4:00 PM if no cycle completed today |
| **11:00 AM** | 🧰 Trunk Upgrade Preview      | Monday       | `trunk_upgrade_guarded.sh`       | Preview-only (`trunk upgrade --dry-run --no-progress`) serialized under `writer.lock`; never mutates repos |

> ProtonDrive one-way backup is **archived**
> (`maintenance/bin/archive/protondrive_backup.sh`) and is not installed by
> `maintenance/install.sh`.

## 🔗 Launch Agent Mapping

### Daily Agents

- `com.abhimehrotra.maint.googledrivebackup.light.plist` → **3:15 AM Tue–Sun**
  (the plist has no `Weekday` key and fires daily; `google_drive_backup.sh`
  exits early on Mondays so the full backup owns that slot)
- `com.abhimehrotra.maint.healthcheck.plist` → **8:30 AM daily**
- `com.abhimehrotra.maint.servicemonitor.plist` → **8:35 AM daily**
- `com.abhimehrotra.maint.systemcleanup.plist` → **9:00 AM daily**
- `com.abhimehrotra.maint.brew.plist` → **10:00 AM daily**
- `com.abhimehrotra.maint.screencapture-nag-remover.plist` → **10:00 AM daily**
- `com.abhimehrotra.maint.gitnexus-autosync.plist` → **12:30 PM daily**, plus
  **2:00 PM and 4:00 PM** same-day retry slots that exit without probing SSH
  once a cycle has completed today
  (Background, Nice 10; gated to `12:30–12:34`, `14:00–14:04`, and `16:00–16:04`)

### Weekly Agent

- `com.abhimehrotra.maint.weekly.plist` → **9:00 AM Monday**
- `com.abhimehrotra.maint.googledrivebackup.full.plist` → **4:00 AM Monday**
- `com.abhimehrotra.maint.trunk-upgrade.plist` → **11:00 AM Monday** (preview-only)

### Monthly Agent

- `com.abhimehrotra.maint.monthly.plist` → **6:00 AM 1st of month**

## 📋 Task Details

### 🏥 Daily Health Check (8:30 AM)

- ✅ System disk usage monitoring
- ✅ Memory and load average checks
- ✅ Kernel panic detection
- ✅ Launch agent status verification
- ✅ Homebrew doctor checks
- ✅ Network connectivity tests
- ✅ Battery status (MacBook)
- ⚠️ Software updates (skipped during automation - no password prompts)

### 🧹 Daily System Cleanup (9:00 AM)

- ✅ User cache cleanup (30+ days old)
- ✅ Temporary file cleanup (7+ days old)
- ✅ Xcode DerivedData cleanup (30+ days old)
- ✅ iOS Simulator cache cleanup
- ✅ Browser cache cleanup (14+ days old)
- ✅ Download folder cleanup (90+ days old)
- ✅ Log file cleanup (30+ days old)
- ✅ Crash report cleanup (30+ days old, `DiagnosticReports` and
  `CrashReporter`)
- ✅ Homebrew cleanup and autoremove
- ✅ Language cache verification (npm, pip, gem)

### 🧠 Daily GitNexus Auto Sync (12:30 PM)

- Runs exactly one direct mirror fast-forward + analyze cycle with
  `max_concurrency: 1` under `writer.lock` (requires native watcher `state=stopped`).
- The same LaunchAgent fires again at **2:00 PM and 4:00 PM** as same-day
  retries. A retry runs only when the per-day ledger
  (`~/.gitnexus/watch/auto-sync-runs-<date>.json`) shows no `cycle-complete`
  for today, and it exits before any SSH probe otherwise, so an unneeded retry
  never raises a 1Password prompt.
- Runs as a launchd Background job at Nice 10; the guard also uses reduced
  priority.
- Start windows (`12:30–12:34`, `14:00–14:04`, and `16:00–16:04` local time)
  prevent delayed post-wake launchd firing from starting GitNexus during
  unexpected hours (`wake-guard-skip`, exit `0`; `--manual` bypasses).
- Timeout behavior is non-destructive: log the issue and exit without
  terminating active analysis or merge writes. Logs and per-repository outcomes
  are under `~/Library/Logs/maintenance/`.
- Exit codes: `0` means every repository was verified current or analyzed (or
  skipped cleanly by ledger/wake window); `1` is a hard wrapper error; `75` is a
  temporary hold (busy, pressure, competing process, SSH unavailable, or 6-hour
  batch timeout); `3` means the batch finished with at least one incomplete
  repository. Ledger outcomes are `cycle-complete`, `cycle-failed`,
  `ssh-unavailable-skip`, `held`, and `wake-guard-skip`.
- Embeddings are enabled only for auto-sync clones `personal-config`,
  `ctrld-sync`, `email-security-pipeline`, and `Seatek_Analysis`; RepoPrompt
  remains excluded.

### 🍺 Daily Homebrew Maintenance (10:00 AM)

- ✅ Package updates (`brew update && brew upgrade`)
- ✅ Cask updates with greedy auto-updates
- ✅ Optional greedy latest updates (if configured)
- ✅ Cleanup and pruning
- ✅ Repository verification

### 📅 Weekly Maintenance (Monday 9:00 AM)

- ✅ Quick system cleanup
- ✅ Node.js module maintenance and verification
- ✅ Google Drive monitoring and optimization
- ✅ Service optimizer
- ✅ Performance optimizer

### 📆 Monthly Deep Maintenance (1st of month 6:00 AM)

- ✅ System cleanup
- ✅ Editor cache cleanup (Cursor, VS Code, Zed)
- ✅ Deep system analysis and reporting
- ✅ Large file discovery and reporting
- ✅ Application remnants analysis
- ✅ Development environment cleanup analysis
- ✅ Browser profile size analysis
- ✅ Comprehensive cleanup recommendations

## 🎯 Key Features

### ✅ Zero Password Prompts

- All scripts configured with `AUTOMATED_RUN=1` environment variable
- Privileged commands skipped during automation
- Fully hands-off operation

### ✅ Rich Notifications

- macOS notifications for all task completions
- Status summaries with task counts and disk space saved
- Failure notifications with error counts

### ✅ Comprehensive Logging

- Individual log files for each script in `~/Library/Logs/maintenance/`
- Launch agent stdout/stderr logs
- Timestamped entries with structured format
- Every entry script creates the log directory at startup (`mkdir -p`), because
  launchd runs without a login shell and a missing directory silently discards
  all output. `lib/common.sh` exposes `ensure_log_dir` for the same check.

### ✅ Self-Healing System

- Individual task failures don't stop other tasks
- Timeout protection for long-running operations
- Graceful error handling and recovery

## 🚀 Ready for Production

**Your maintenance automation system is now perfectly aligned with your calendar
schedule and ready for completely automated operation!**

All 5 recurring events from your calendar are now matched:

- ✅ 🏥 System Health Check: 8:30 AM - 8:45 AM Daily
- ✅ 🧹 System Cleanup: 9:00 AM - 9:20 AM Daily
- ✅ 🍺 Homebrew Maintenance: 10:00 AM - 10:30 AM Daily
- ✅ 📅 Weekly Maintenance: 9:00 AM - 9:45 AM Every Monday
- ✅ 📆 Monthly Maintenance: 6:00 AM - 7:00 AM 1st of each month
