#!/usr/bin/env bash
#
# Sync All Configs - Master Symlink Management Script
# Creates symlinks from repository configuration files to home directory
# Ensures repository updates automatically reflect in home directory
#
# Usage: ./scripts/sync_all_configs.sh [--dry-run]
#
# SAFETY: --dry-run previews symlink/copy actions without mutating $HOME.
# Recovery: sync backs up displaced files as *.backup.<timestamp>; restore with
#   mv <path>.backup.<ts> <path>
# See docs/destructive-automation-safety.md.

set -Eeuo pipefail

# Repository root (absolute path)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${REPO_ROOT:-"$(cd "$SCRIPT_DIR/.." && pwd)"}"

DRY_RUN=0
for arg in "$@"; do
	case "$arg" in
	--dry-run | -n)
		DRY_RUN=1
		;;
	-h | --help)
		cat <<'EOF'
Usage: sync_all_configs.sh [--dry-run]

  --dry-run   Preview symlink/copy/backup actions; do not mutate $HOME.

Recovery: displaced files are saved as <path>.backup.<timestamp>.
EOF
		exit 0
		;;
	*)
		echo "error: unknown argument: $arg" >&2
		exit 2
		;;
	esac
done

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Helper functions
log() { printf '%b\n' "${BLUE}[INFO]${NC} $*"; }
success() { printf '%b\n' "${GREEN}[OK]${NC} $*"; }
warn() { printf '%b\n' "${YELLOW}[WARN]${NC} $*"; }
error() { printf '%b\n' "${RED}[ERROR]${NC} $*" >&2; }

# Ensure we're in the repo root
if [[ ! -d $REPO_ROOT ]]; then
	error "Repository root not found: $REPO_ROOT"
	exit 1
fi

cd "$REPO_ROOT"

# shellcheck source=scripts/lib/config-links.sh
source "$SCRIPT_DIR/lib/config-links.sh"
if [[ $DRY_RUN -eq 0 ]]; then
	config_require_perl
fi

echo "=========================================="
echo "Syncing Configuration Files to Home Directory"
echo "=========================================="
if [[ $DRY_RUN -eq 1 ]]; then
	echo "[DRY RUN] Preview only — no home-directory mutations."
fi
echo ""

# 1. SSH Configuration (files)
log "Setting up SSH configuration..."

config_require_target "$REPO_ROOT/configs/ssh/config" file
config_require_target "$REPO_ROOT/configs/ssh/agent.toml" file
config_prepare_ssh_dirs

config_sync_link "$HOME/.ssh/config" "$REPO_ROOT/configs/ssh/config" file 600
config_sync_link "$HOME/.ssh/agent.toml" "$REPO_ROOT/configs/ssh/agent.toml" file 600

# 2. Fish Shell Configuration (directory)
log "Setting up Fish shell configuration..."
config_sync_link "$HOME/.config/fish" "$REPO_ROOT/configs/.config/fish" directory

# 2b. Starship Prompt Configuration (file)
# The Dracula palette lives here. Kaku shell integration and the zsh/fish
# prompt both read ~/.config/starship.toml, so it must be a real path in $HOME.
log "Setting up Starship prompt configuration..."
config_sync_link \
	"$HOME/.config/starship.toml" \
	"$REPO_ROOT/configs/.config/starship.toml" \
	file

# 3. Cursor Configuration (directory)
log "Setting up Cursor IDE configuration..."
config_sync_link "$HOME/.cursor" "$REPO_ROOT/.cursor" directory

# 4. VS Code Configuration (directory)
log "Setting up VS Code configuration..."
config_sync_link "$HOME/.vscode" "$REPO_ROOT/.vscode" directory

# 5. Git Configuration (file, if exists)
if [[ -e "$REPO_ROOT/configs/.gitconfig" || -L "$REPO_ROOT/configs/.gitconfig" ]]; then
	log "Setting up Git configuration..."
	config_require_target "$REPO_ROOT/.gitmessage" file
	config_sync_link "$HOME/.gitconfig" "$REPO_ROOT/configs/.gitconfig" file

	# Ensure Git commit template from this repo is available at the configured path
	# ASSUMES: configs/.gitconfig uses ~/.config/git/commit-template.personal-config.txt
	# as the commit.template location (expanded to $HOME/.config/git/commit-template.personal-config.txt).
	# This prevents "could not read template" errors on fresh installs.
	log "Ensuring Git commit template is configured..."
	config_sync_link \
		"$HOME/.config/git/commit-template.personal-config.txt" \
		"$REPO_ROOT/.gitmessage" \
		file
else
	warn "No .gitconfig found in repo (skipping)"
fi

# 6. Local Configuration (directory, if exists)
if [[ -e "$REPO_ROOT/configs/.local" || -L "$REPO_ROOT/configs/.local" ]]; then
	log "Setting up local configuration..."
	config_sync_link "$HOME/.local" "$REPO_ROOT/configs/.local" directory
else
	warn "No .local directory found in repo (skipping)"
fi

# 7. GitHub Configuration (directory, if exists)
if [[ -d "$REPO_ROOT/.github" ]]; then
	log "Setting up GitHub configuration..."
	# Note: .github in home is less common, but we'll create it if requested
	# Most users don't need this, so we'll skip it by default
	# Uncomment if needed:
	# config_sync_link "$HOME/.github" "$REPO_ROOT/.github" directory
	log "Skipping ~/.github (typically not needed in home directory)"
fi

# 8. Antigravity Proactive Skills and Safety Hook (if exists)
if [[ -f "$REPO_ROOT/scripts/antigravity-proactive-ctl.sh" ]]; then
	if [[ $DRY_RUN -eq 1 ]]; then
		log "[DRY RUN] Would deploy Antigravity proactive runtime via antigravity-proactive-ctl.sh install"
	else
		log "Deploying Antigravity proactive runtime, skills, and safety hook (copy-on-deploy)..."
		bash "$REPO_ROOT/scripts/antigravity-proactive-ctl.sh" install
	fi
elif [[ -d "$REPO_ROOT/configs/antigravity/skills" ]]; then
	scan_rc=0
	grep -rq '\.gemini/config/proactive/' "$REPO_ROOT/configs/antigravity" 2>/dev/null || scan_rc=$?
	if [[ ${scan_rc} -eq 0 ]]; then
		error "Missing required controller $REPO_ROOT/scripts/antigravity-proactive-ctl.sh; refusing to activate Antigravity skills or hooks without deploying runtime files under \$HOME/.gemini/config/proactive/"
		exit 1
	elif [[ ${scan_rc} -ge 2 ]]; then
		error "Failed scanning $REPO_ROOT/configs/antigravity for runtime path references (grep exited ${scan_rc})"
		exit 1
	fi
	log "Setting up Antigravity proactive skills and safety hook..."
	if [[ $DRY_RUN -eq 0 ]]; then
		mkdir -p "$HOME/.gemini/config/skills" "$HOME/.gemini/antigravity/proactive-reports" "$HOME/.gemini/antigravity/worktrees"
		chmod 700 "$HOME/.gemini/antigravity/proactive-reports" "$HOME/.gemini/antigravity/worktrees" 2>/dev/null || true
	fi
	for agy_skill_dir in "$REPO_ROOT"/configs/antigravity/skills/*; do
		[[ -d $agy_skill_dir ]] || continue
		agy_skill_name="${agy_skill_dir##*/}"
		config_sync_link \
			"$HOME/.gemini/config/skills/$agy_skill_name" \
			"$agy_skill_dir" \
			directory
	done
	if [[ -e "$REPO_ROOT/configs/antigravity/hooks.json" || -L "$REPO_ROOT/configs/antigravity/hooks.json" ]]; then
		config_sync_link \
			"$HOME/.gemini/config/hooks.json" \
			"$REPO_ROOT/configs/antigravity/hooks.json" \
			file
	fi
fi

# 9. Mole user config (files copied rather than symlinked)
# Mole rewrites these files from its interactive editors (e.g. `mole clean
# --whitelist`), and it writes atomically via a temp file plus rename. A
# symlink would be replaced by a regular file on the first such write,
# silently breaking the link, so the repo copies are deployed by copy.
# All three files the installed Mole reads from ~/.config/mole/ are synced:
#   whitelist          - protected paths enforced by safe_clean
#   purge_paths        - paths Mole may purge
#   whitelist_optimize - checks skipped during optimization runs
# Without this sync, repo whitelist fixes (e.g. the 2026-11-22 ~/.sonar
# protection) never reach the installed Mole that actually runs.
mole_sync_one() {
	local name="$1"
	local src="$REPO_ROOT/configs/.config/mole/$name"
	local dst="$HOME/.config/mole/$name"
	if [[ ! -f $src ]]; then
		warn "No Mole $name found in repo (skipping)"
		return 0
	fi
	if [[ $DRY_RUN -eq 0 ]]; then
		mkdir -p "$(dirname "$dst")"
	fi
	if [[ -f $dst ]] && cmp -s "$src" "$dst"; then
		success "Mole $name is up to date"
		return 0
	fi
	if [[ -f $dst ]]; then
		local local_backup
		local_backup="${dst}.backup.$(date +%Y%m%d_%H%M%S)"
		if [[ $DRY_RUN -eq 1 ]]; then
			log "[DRY RUN] Would back up existing Mole $name to $local_backup"
		else
			log "Backing up existing Mole $name to $local_backup"
			cp "$dst" "$local_backup"
		fi
	fi
	if [[ $DRY_RUN -eq 1 ]]; then
		log "[DRY RUN] Would deploy Mole $name from repo"
		success "[DRY RUN] Planned Mole $name deploy"
		return 0
	fi
	cp "$src" "$dst"
	success "Deployed Mole $name from repo"
}

log "Setting up Mole user config..."
mole_sync_one whitelist
mole_sync_one purge_paths
mole_sync_one whitelist_optimize

# 10. CleanMyMac ignore list (applied through the vendor CLI)
# The ignore list lives in an encrypted binary store, so the repo tracks a
# declarative path list and reconciles it with the CLI.
CMM_APPLY="$REPO_ROOT/scripts/apply_cleanmymac_ignores.sh"
if [[ -x $CMM_APPLY ]]; then
	if [[ $DRY_RUN -eq 1 ]]; then
		log "[DRY RUN] Would reconcile CleanMyMac ignore list via $CMM_APPLY"
	else
		log "Reconciling CleanMyMac ignore list..."
		if "$CMM_APPLY" >/dev/null 2>&1; then
			success "CleanMyMac ignore list reconciled"
		else
			warn "CleanMyMac ignore list not reconciled (run $CMM_APPLY to see why)"
		fi
	fi
fi

# 11. Maintenance deploy drift check (advisory only)
# ~/Library/Maintenance is a real directory populated by copy, so live scripts
# no longer track the checked-out branch. That is deliberate: a symlink into the
# repo let a `git checkout` silently rewrite production behaviour.
#
# This is a WARNING, never a deploy. Running a deploy from here would copy
# whatever branch happens to be checked out into the live tree, which is exactly
# the cross-branch contamination this decoupling removed. Deploys stay manual:
#   ./scripts/deploy_maintenance.sh
DEPLOY_SCRIPT="$REPO_ROOT/scripts/deploy_maintenance.sh"
if [[ -x $DEPLOY_SCRIPT ]]; then
	if "$DEPLOY_SCRIPT" --check >/dev/null 2>&1; then
		success "Live maintenance tree matches the repo"
	else
		warn "Live maintenance tree has drifted from the repo"
		warn "Review with: ./scripts/deploy_maintenance.sh --dry-run"
		warn "Apply with:  ./scripts/deploy_maintenance.sh"
	fi
fi

echo ""
echo "=========================================="
success "Configuration sync completed!"
echo "=========================================="
echo ""
echo "Next steps:"
echo "1. Verify symlinks: ./scripts/verify_all_configs.sh"
echo "2. Reload fish shell: exec fish"
echo "3. Install/update Fish plugins (Hydro, etc): ./scripts/bootstrap_fish_plugins.sh"
echo "   (fallback if Fisher already installed: fish -lc 'fisher update')"
echo "4. Test Control D functions: nm-status"
echo ""
