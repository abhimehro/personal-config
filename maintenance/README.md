# 🛠️ Automated Maintenance System

A comprehensive automated maintenance system for macOS that keeps your system
clean, updated, and healthy with minimal manual intervention.

## Destructive ops / dry-run

Preview a standalone job before running it:

```bash
./maintenance/bin/system_cleanup.sh --dry-run
./maintenance/bin/quick_cleanup.sh --dry-run
./maintenance/bin/editor_cleanup.sh --dry-run
./maintenance/bin/document_backup.sh --dry-run
```

`--dry-run` (or `-n`) overrides `DRY_RUN` in the environment and local config.
These previews print to the terminal without deleting, rewriting, creating
backup archives, or appending maintenance logs. File sweeps list matching
paths; package-manager cleanup and some application-specific operations are
described rather than executed. Live runs may also remove directories emptied
by preceding deletions. The backup preview assumes the new archive succeeds.

`systemstats_purge.sh`, `brew_maintenance.sh`, `node_maintenance.sh`,
`dev_maintenance.sh`, and `performance_optimizer.sh disk|apps` also accept
`--dry-run`. `execute_cleanup.sh` and `google_drive_backup.sh` already default
to preview; they require `--yes` and `--run`, respectively, to apply changes.
An explicit `--dry-run` wins over those flags in either order. Scheduled jobs
keep their existing live defaults and protection rules.

Live deletion records distinguish success, failure, and incomplete scans. They
escape filenames so spaces and control characters stay in one record. Look in
the job's maintenance log or command output. These logs include local paths;
review them before sharing. See the [approval boundaries and recovery
notes](../docs/destructive-automation-safety.md).

Unattended privileged operations use `sudo -n` rather than prompting. If a
launchd domain's status cannot be read, the service monitor reports the skip
and does not try to change services in that domain.

## 📊 System Status

**Current Status**: ✅ **Fully Operational**

- **Scripts**: All working and tested with actionable notifications
- **Automation**: 11 launch agents installed by `maintenance/install.sh`
  (`com.abhimehrotra.maint.*` labels)
- **Last Update**: August 2026
- **Dependencies**: terminal-notifier (for interactive notifications)

## ⚡ Raycast Quick Actions

Use these Raycast scripts (installed under `~/Library/Maintenance/bin/`) to
trigger maintenance from the launcher:

- `raycast-brew-maintenance.sh` — Homebrew maintenance (update/upgrade/cleanup)
- `raycast-system-cleanup.sh` — System cleanup
- `raycast-document-backup.sh` — Backup Documents/Desktop/Scripts + configs
- `raycast-package-updates.sh` — Package managers (npm/pip/gem/cargo/mas)
- `raycast-dev-maintenance.sh` — Dev toolchains + cache cleanup + health check

Setup in Raycast:

1. Add a “Script Command” and point to the desired
   `~/Library/Maintenance/bin/raycast-*.sh`.
2. Optional env overrides per action:
   - `TARGET_BREW_SCRIPT` to point at a custom brew maintenance path.
   - `TARGET_CLEANUP_SCRIPT`, `TARGET_DOC_BACKUP_SCRIPT`,
     `TARGET_PACKAGE_UPDATES_SCRIPT`, `TARGET_DEV_MAINT_SCRIPT` similarly.
3. Keep scripts executable: `chmod +x ~/Library/Maintenance/bin/raycast-*.sh`.

Notes:

- These wrappers call the unified maintenance scripts shipped by
  personal-config; no dependency on the old `~/Scripts` location.
- Outputs are shown inline in Raycast; full logs remain under
  `~/Library/Logs/maintenance/` via the underlying tasks.

## Leave-alone process policy (RAM-pressure safety)

Under memory pressure, pausing or killing Apple diagnostic agents
(`ReportCrash*`) while `launchd` respawns them creates a relaunch loop (stopped
`T` processes, extreme load).

- **Policy library**: `maintenance/lib/process_exclusions.sh` (sourced by
  optimizers/monitors)
- **Crash-reporter observation only**: `scripts/report-daemons-watchdog.sh` +
  LaunchAgent `launch-agents/com.speedybee.report-daemons-watchdog.plist`; it
  never disables or kills Apple's launchd-managed reporters
- **Never automate against**: `launchd`, `kernel_task`, `WindowServer`,
  `coreaudiod`, active Spotlight (`mds*`), VM guest services, VPN/auth agents
  listed in the exclusions file
- **Eligible targets**: idle user helpers / Electron-family apps (renice or App
  Tamer AutoSlow only)

## ✨ Features

### 🔄 Automated Schedules

- Daily Health Check: 8:30 AM - System health monitoring
- Daily Service Monitor: 8:35 AM - Optimizes background services (safe mode)
- Daily System Cleanup: 9:00 AM - System maintenance
- Daily Brew Maintenance: 10:00 AM - Homebrew packages + comprehensive cask
  updates
- Daily Nag Remover: 10:00 AM - Suppresses persistent screen capture alerts
- Weekly Maintenance: Monday 9:00 AM - Comprehensive weekly tasks
- Monthly Maintenance: 1st of month 6:00 AM - Deep system maintenance
- Google Drive Backup (Light): 3:15 AM Tue–Sun — home backup light mode
- Google Drive Backup (Full): Monday 4:00 AM — fuller Google Drive backup
- GitNexus Auto Sync: daily at 12:30 PM with retries at 2:00 PM and 4:00 PM;
  low-priority background job gated to `12:30–12:34`, `14:00–14:04`, and
  `16:00–16:04` local start windows (`--manual` bypasses)
- Trunk Upgrade Preview: Monday 11:00 AM — preview-only
  (`trunk upgrade --dry-run --no-progress`) serialized under `writer.lock`
- ProtonDrive Backup: **archived** (`bin/archive/protondrive_backup.sh`); not
  installed by `install.sh` (use
  `macos/com.abhimehrotra.protondrive-backup.plist` only if you intentionally
  re-enable it)

### GitNexus Auto Sync (Daily at 12:30 PM)

- Runs one direct mirror fast-forward + analyze cycle with `max_concurrency: 1`
  under `writer.lock` (does not start the native watcher; requires
  `state=stopped`).
- Launchd classifies it as `Background` and applies `Nice=10`; the guard also
  runs at reduced priority.
- Launchd can coalesce or delay a scheduled event while the Mac sleeps.
  Scheduled starts are accepted only within `12:30–12:34`, `14:00–14:04`, and
  `16:00–16:04` local time; delayed starts outside those windows log
  `wake-guard-skip` and exit `0` without probing SSH. Use `--manual` to bypass.
- A six-hour timeout logs an alert and exits (`75`) without stopping or killing
  an active analyzer, keeping the group marker in `writer.lock` so a later run
  recovers safely once the active process finishes.
- Each run writes `gitnexus-auto-sync-<timestamp>.log` under
  `~/Library/Logs/maintenance/`, including start/end times and verified/incomplete
  outcomes. Review timeout or hold logs manually.
- Embeddings are enabled in the auto-sync clones only for `personal-config`,
  `ctrld-sync`, `email-security-pipeline`, and `Seatek_Analysis` via each
  `.gitnexusrc`. RepoPrompt stays out of `watch_config.yml`.
- Manual one-cycle command:
  `~/Library/Maintenance/bin/gitnexus_auto_sync_once.sh --manual` (delegates to
  `repo_maintenance_guard.py sync --manual`; optionally symlinked locally at
  `~/.local/bin/gitnexus-safe`).
  Legacy `--force-target-embeddings` and `GITNEXUS_AUTO_SYNC_*` overrides were
  removed in favor of the single-writer guard.
- The guard validates `max_concurrency: 1`, `analyze_timeout: 30m`,
  `repo_git_timeout: 1m`, and `analyze_failure_threshold: 3` in
  `watch_config.yml`, and confirms the native watcher reports `state=stopped`
  before syncing mirrors directly under `writer.lock`.
- **Same-day retries.** The LaunchAgent also fires at 2:00 PM and 4:00 PM. Each
  retry exits before any SSH probe when a cycle already completed today, so it
  never raises a 1Password prompt. A retry is a full scheduled run and still
  needs working SSH authentication.
- **Per-day ledger.** Each scheduled run appends its outcome to
  `~/.gitnexus/watch/auto-sync-runs-<date>.json`. Outcomes are
  `cycle-complete`, `cycle-failed`, `ssh-unavailable-skip`, `held`, and
  `wake-guard-skip`.
  An SSH skip records unavailable authentication, not whether a biometric prompt
  was presented or approved.
- **Clone repair.** Only after the watcher reports stopped, the helper moves
  a stranded, untracked root `.gitnexusrc` into a unique directory under
  `.git/stranded/` when the matching local origin branch tracks that file.
  The helper never cleans overlays, restores tracked edits, or removes ignored files.
- **Native module check.** If GitNexus fails with `ERR_DLOPEN_FAILED` or
  `MODULE_NOT_FOUND`, the guard holds (`75`) immediately and logs the error
  without falling back to the global npm install.

### 🏥 Health Monitoring

- **Disk Usage**: Monitor and alert on disk space
- **Memory Status**: Track free memory and pressure
- **System Load**: Monitor system performance
- **Launch Agents**: Check for failed services
- **Network**: Verify connectivity
- **Battery**: Monitor charging status and health
- **Software Updates**: Check for available updates
- **Crash Detection**: Monitor for recent system crashes
- **Homebrew Health**: Validate package manager status
- **Interactive Notifications**: Click-to-view-logs for all tasks
- **Error Summaries**: Consolidated error reports with context

### 🧹 System Cleaning

- **Cache Management**: Clean application and system caches
- **Downloads**: Clean old files from Downloads folder
- **Temporary Files**: Remove old temporary files
- **Browser Caches**: Clean browser cache files safely
- **Package Caches**: Clean Homebrew, npm, and other package caches
- **Log Rotation**: Manage and rotate system logs

### 📦 Comprehensive Package Management

- **Homebrew Packages**: Regular formula updates with health checks
- **Homebrew Casks**: Auto-updating app support with `--greedy-auto-updates`
- **Version :latest Casks**: Optional updates for apps with frequent releases
- **Service Management**: Automatic restart of failed Homebrew services
- **Cache Cleanup**: Automatic pruning of old versions and cache files

## 🚀 Quick Start

### Prerequisites

```bash
# Install terminal-notifier for interactive notifications
brew install terminal-notifier
```

### Manual Commands

```bash
# Run health check
~/Library/Maintenance/bin/health_check.sh

# Run quick cleanup
~/Library/Maintenance/bin/quick_cleanup.sh

# Run weekly maintenance
~/Library/Maintenance/bin/run_all_maintenance.sh weekly

# Run monthly maintenance (comprehensive)
# Use FORCE_RUN=1 on non-1st days so editor/deep-cleaner sub-scripts also run.
FORCE_RUN=1 ~/Library/Maintenance/bin/run_all_maintenance.sh monthly

# View logs interactively
~/Library/Maintenance/bin/view_logs.sh health_check  # View health check logs
~/Library/Maintenance/bin/view_logs.sh summary       # View error summary
~/Library/Maintenance/bin/view_logs.sh weekly        # View weekly logs
```

### Check Automation Status

```bash
# View all maintenance launch agents
launchctl list | grep com.abhimehrotra

# Check logs
ls ~/Library/Logs/maintenance/

# View recent health report
ls ~/Library/Logs/maintenance/health_report-*.txt | tail -1 | xargs cat

# View latest error summary
~/Library/Maintenance/bin/view_logs.sh summary

# View specific task logs
~/Library/Maintenance/bin/view_logs.sh quick_cleanup
```

## 📁 Directory Structure

```
maintenance/
├── bin/                          # Executable Scripts
│   ├── run_all_maintenance.sh    # Master orchestration script
│   ├── weekly_maintenance.sh     # Compatibility shim to run_all_maintenance.sh weekly
│   ├── monthly_maintenance.sh    # Compatibility shim to run_all_maintenance.sh monthly
│   ├── health_check.sh           # System health monitoring
│   ├── quick_cleanup.sh          # Quick system cleanup
│   ├── brew_maintenance.sh       # Homebrew maintenance
│   ├── node_maintenance.sh       # Node.js maintenance
│   ├── google_drive_monitor.sh       # Google Drive monitoring
│   ├── system_cleanup.sh         # System cleanup
│   ├── view_logs.sh              # Interactive log viewer (NEW)
│   ├── generate_error_summary.sh # Error consolidation tool (NEW)
│   ├── smart_scheduler.sh        # Intelligent scheduling
│   └── archive/                  # Archived/broken scripts
├── conf/                        # Configuration Files
│   └── config.env              # Main configuration
├── lib/                         # Library Files
│   ├── common.sh               # Shared functions
│   └── archive/                # Archived libraries
├── tmp/                         # Temporary Files & Logs
└── docs/                        # Documentation
```

## ⚙️ Configuration

### Main Configuration (`conf/config.env`)

`config.env` runs as shell code. Use a readable regular file (not a symlink),
owned by the running user or root, with no group/other write bits (for example
`0600` or `0644`). Its containing directory must also be a real directory
owned by the running user or root and not writable by group/other. A missing
optional configuration uses defaults; an unsafe one aborts the job. Keep the
installation, parent directories, and any ACLs trusted. In particular, do not
run a user-writable installation as root.

Key settings you can customize:

```bash
# Disk space warnings
DISK_WARN_PCT=80           # Warning threshold
DISK_CRIT_PCT=90           # Critical threshold

# Cleanup settings
CLEANUP_CACHE_DAYS=30      # Clean caches older than 30 days
TMP_CLEAN_DAYS=7           # Clean temp files older than 7 days

# Log retention
LOG_RETENTION_DAYS=60      # Keep logs for 60 days

# Package management
UPDATE_HOMEBREW=1          # Auto-update Homebrew packages
UPDATE_MAS_APPS=1          # Auto-update Mac App Store apps
```

## 📋 Launch Agent Schedules

### Active Schedules

Labels below match what `maintenance/install.sh` writes
(`com.abhimehrotra.maint.*`). That installer is authoritative: it generates
`~/Library/LaunchAgents/com.abhimehrotra.maint.*.plist` and snapshots the same
files into `maintenance/launchd/`. Older `…maintenance.*` names live under
`maintenance/launchd/archive/`. `sync-launchagents` does **not** cover this
path; it only syncs `media-streaming/launchd` and `launch-agents`.

1. **Daily Health Check** (`com.abhimehrotra.maint.healthcheck`)
   - Time: 8:30 AM daily
   - Script: `health_check.sh`
   - Purpose: System health monitoring
   - Notifications: ✅ Click to view logs

2. **Daily Brew Maintenance** (`com.abhimehrotra.maint.brew`)
   - Time: 10:00 AM daily
   - Script: `brew_maintenance.sh`
   - Purpose: Homebrew packages + comprehensive cask updates
   - Notifications: ✅ Click to view logs

3. **Daily Nag Remover** (`com.abhimehrotra.maint.screencapture-nag-remover`)
   - Time: 10:00 AM daily
   - Script: `screencapture_nag_remover.sh`
   - Purpose: Suppresses persistent macOS screen capture alerts
   - Note: Requires Full Disk Access for `/bin/bash`

4. **Daily Service Monitor** (`com.abhimehrotra.maint.servicemonitor`)
   - Time: 8:35 AM daily
   - Script: `service_monitor.sh`
   - Purpose: Disables unused background services (without killing widgets)

5. **Daily System Cleanup** (`com.abhimehrotra.maint.systemcleanup`)
   - Time: 9:00 AM daily (9:30 AM on Mondays to avoid collision)
   - Script: `system_cleanup.sh`
   - Purpose: System maintenance

6. **Weekly Maintenance** (`com.abhimehrotra.maint.weekly`)
   - Time: Monday 9:00 AM
   - Script: `run_all_maintenance.sh weekly`
   - Purpose: quick cleanup, node maintenance, Google Drive monitoring, service
     & performance optimizers
   - Notifications: ✅ Click to view error summary

7. **Monthly Maintenance** (`com.abhimehrotra.maint.monthly`)
   - Time: 1st of month 6:00 AM
   - Script: `run_all_maintenance.sh monthly`
   - Purpose: system cleanup, editor cleanup, deep cleaner
   - Notifications: ✅ Click to view error summary

8. **Google Drive Backup (Light)**
   (`com.abhimehrotra.maint.googledrivebackup.light`)
   - Time: 3:15 AM Tue–Sun
   - Purpose: Light-mode Google Drive home backup

9. **Google Drive Backup (Full)**
   (`com.abhimehrotra.maint.googledrivebackup.full`)
   - Time: Monday 4:00 AM
   - Purpose: Fuller Google Drive backup

10. **Daily GitNexus Auto Sync** (`com.abhimehrotra.maint.gitnexus-autosync`)
    - Time: 12:30 PM daily, retries 2:00 PM & 4:00 PM (5-min start windows)
    - Script: `gitnexus_auto_sync_once.sh`
    - Purpose: Single-writer mirror fast-forward & analyze cycle under `writer.lock`

11. **Weekly Trunk Upgrade Preview** (`com.abhimehrotra.maint.trunk-upgrade`)
    - Time: Monday 11:00 AM
    - Script: `trunk_upgrade_guarded.sh`
    - Purpose: Preview-only `trunk upgrade --dry-run --no-progress` under `writer.lock`

12. **ProtonDrive Backup** (archived — not installed by `install.sh`)
    - Optional: `macos/com.abhimehrotra.protondrive-backup.plist`
    - Script: `bin/archive/protondrive_backup.sh`
    - Historical:
      `maintenance/launchd/com.abhimehrotra.maintenance.protondrivebackup.plist`

## 📊 Monitoring & Logs

### Interactive Notifications

All maintenance tasks send **interactive notifications** via terminal-notifier:

- **Click any notification** to open relevant logs in TextEdit
- **Error summaries** consolidate issues across all tasks
- **Lock context** shows concurrent execution handling
- **Actionable alerts** link directly to problem areas

### Log Locations

- **Script Logs**: `~/Library/Logs/maintenance/`
- **Error Summaries**: `~/Library/Logs/maintenance/error_summary-*.txt`
- **Lock Context**: `~/Library/Logs/maintenance/lock_context.log`
- **Health Reports**: `~/Library/Logs/maintenance/health_report-*.txt`

### Health Report Contents

```
Disk usage for /: 15%
Free memory: 58 MB
System load averages: 4.97 5.25 5.50
Kernel panic-like log entries in last 24h: 0
Launch agents: All running normally
brew doctor: System ready to brew
Outdated Homebrew packages: 0
Software updates: None available
Network connectivity: OK
Recent crash logs (last 24h): 0
Battery status: 87%; charging
```

### Checking System Status

```bash
# View launch agent status
launchctl list | grep -E 'com\.abhimehrotra'

# Check recent logs
ls -la ~/Library/Logs/maintenance/ | tail -10

# View latest health report
ls ~/Library/Logs/maintenance/health_report-*.txt | tail -1 | xargs cat
```

## 🔧 Troubleshooting

### Common Issues

**Notifications Not Working**

```bash
# Install terminal-notifier if missing
brew install terminal-notifier

# Test notification system
terminal-notifier -title "Test" -message "Click me" \
  -execute "~/Library/Maintenance/bin/view_logs.sh summary"
```

**Launch Agent Not Running**

```bash
# Check status
launchctl list | grep com.abhimehrotra

# Reload if needed
launchctl kickstart -k gui/$(id -u)/com.abhimehrotra.maint.healthcheck
```

**Script Permissions**

```bash
# Fix permissions
chmod +x ~/dev/personal-config/maintenance/bin/*.sh
```

**Log Directory Missing**

```bash
# Create log directories
mkdir -p ~/Library/Logs/maintenance
mkdir -p ~/dev/personal-config/maintenance/tmp
```

## 🔄 Updates & Maintenance

This maintenance system is self-maintaining, but you can:

1. **Update Scripts**: Pull latest versions from your personal-config repository
2. **Modify Schedules**: Edit launch agent plist files in
   `~/Library/LaunchAgents/`
3. **Customize Settings**: Edit `conf/config.env`
4. **Add New Scripts**: Place in `bin/` directory and update
   `run_all_maintenance.sh`

## 📈 Performance Impact

- **CPU Usage**: Minimal (runs during low-activity hours)
- **Disk Space**: Saves space by cleaning caches and old files
- **Network**: Minimal (only for update checks)
- **Battery**: Scheduled during charging hours when possible

## 🎯 Benefits

✅ **Automated System Health Monitoring** ✅ **Proactive Issue Detection** ✅
**Automatic Package Updates** ✅ **System Cleanup & Optimization** ✅ **Detailed
Logging & Reporting** ✅ **Zero Manual Intervention Required** ✅ **Customizable
Schedules & Settings**

---

_Last Updated: September 2026 - Align docs with `install.sh` labels; document
GitNexus one-cycle auto-sync; ProtonDrive archived_
