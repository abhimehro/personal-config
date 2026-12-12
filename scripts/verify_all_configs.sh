#!/usr/bin/env bash
#
# Verify All Configs - Symlink Verification Script
# Verifies all configuration symlinks are correctly established
#
# Usage: ./scripts/verify_all_configs.sh

set -Eeuo pipefail

# Repository root (absolute path)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${REPO_ROOT:-"$(cd "$SCRIPT_DIR/.." && pwd)"}"
# shellcheck source=scripts/lib/config-links.sh
source "$SCRIPT_DIR/lib/config-links.sh"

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

failures=0

# Performance Optimization: Detect stat command format once
# Avoids forking a failing process on every check for cross-platform support
if stat -f %Mp%Lp . >/dev/null 2>&1; then
	# BSD/macOS stat
	get_perms() {
		stat -f %Mp%Lp "$1" 2>/dev/null || echo ""
	}
else
	# GNU/Linux stat
	get_perms() {
		stat -c %a "$1" 2>/dev/null || echo ""
	}
fi

# Verify a file symlink
verify_file_link() {
	local link="$1"
	local expected_target="$2"
	local name="$3"
	local expected_perms="${4-}" # Optional expected permissions

	config_verify_link "$link" "$expected_target" file || return 1

	# Check (and repair) the repo file's mode, never the symlink's.
	if [[ -n $expected_perms ]]; then
		local actual_perms
		actual_perms=$(get_perms "$expected_target")
		if [[ ! $actual_perms =~ ^[0-7]+$ ]]; then
			error "$name target file permissions could not be determined"
			return 1
		fi

		if ((8#$actual_perms != 8#$expected_perms)); then
			warn "$name target file permissions are $actual_perms (expected $expected_perms)"
			if ! chmod "$expected_perms" "$expected_target"; then
				error "Could not fix permissions on target: $expected_target"
				return 1
			fi
		fi
		success "$name permissions are correct ($expected_perms)"
	fi

	success "$name -> $expected_target"
	return 0
}

# Verify a directory symlink
verify_dir_link() {
	local link="$1"
	local expected_target="$2"
	local name="$3"

	config_verify_link "$link" "$expected_target" directory || return 1

	success "$name -> $expected_target"
	return 0
}

echo "=========================================="
echo "Verifying Configuration Symlinks"
echo "=========================================="
echo ""

# 1. SSH Configuration
echo "== SSH Configuration =="
verify_file_link "$HOME/.ssh/config" "$REPO_ROOT/configs/ssh/config" "$HOME/.ssh/config" "600" || ((++failures))
verify_file_link "$HOME/.ssh/agent.toml" "$REPO_ROOT/configs/ssh/agent.toml" "$HOME/.ssh/agent.toml" "600" || ((++failures))

# Check SSH control directory
if [[ -d "$HOME/.ssh/control" ]]; then
	perms=$(get_perms "$HOME/.ssh/control")

	if [[ -n $perms ]]; then
		perms_normalized=$((10#$perms))
		if [[ $perms_normalized -eq 700 ]]; then
			success "$HOME/.ssh/control exists with correct permissions (700)"
		else
			warn "$HOME/.ssh/control permissions are $perms (expected 700)"
		fi
	else
		warn "$HOME/.ssh/control permissions could not be determined"
	fi
else
	warn "$HOME/.ssh/control directory does not exist"
fi

# 2. Fish Shell Configuration
echo ""
echo "== Fish Shell Configuration =="
fish_verified=false
if verify_dir_link "$HOME/.config/fish" "$REPO_ROOT/configs/.config/fish" "$HOME/.config/fish"; then
	fish_verified=true
else
	((++failures))
fi

# 2b. Starship Prompt Configuration
echo ""
echo "== Starship Prompt Configuration =="
if verify_file_link "$HOME/.config/starship.toml" "$REPO_ROOT/configs/.config/starship.toml" "$HOME/.config/starship.toml"; then
	if grep -q '^palette = "dracula"' "$HOME/.config/starship.toml" 2>/dev/null; then
		success "Starship Dracula palette configured"
	else
		warn "Starship Dracula palette not found in starship.toml"
	fi
else
	((++failures))
fi

# Check if NM_ROOT is set in fish config
if [[ $fish_verified == true && -f "$HOME/.config/fish/config.fish" ]]; then
	if grep -q "NM_ROOT" "$HOME/.config/fish/config.fish" 2>/dev/null; then
		success "NM_ROOT environment variable found in fish config"
	else
		warn "NM_ROOT environment variable not found in fish config"
	fi
fi

# Check if Control D functions exist
if [[ $fish_verified == true && -d "$HOME/.config/fish/functions" ]]; then
	function_count=0
	for func in nm-browse nm-privacy nm-gaming nm-vpn nm-status nm-regress nm-cd-status; do
		if [[ -f "$HOME/.config/fish/functions/$func.fish" ]]; then
			function_count=$((function_count + 1))
		fi
	done
	if [[ $function_count -eq 7 ]]; then
		success "All Control D fish functions found ($function_count/7)"
	else
		warn "Some Control D fish functions missing ($function_count/7 found)"
	fi

	# Check for greeting function
	if [[ -f "$HOME/.config/fish/functions/fish_greeting.fish" ]]; then
		success "Custom greeting function found"
	else
		log "No custom greeting function (using default)"
	fi

	# Check Hydro prompt is listed (installed/updated via Fisher using fish_plugins)
	hydro_listed=0
	if [[ -f "$HOME/.config/fish/fish_plugins" ]]; then
		if grep -q "^jorgebucaran/hydro$" "$HOME/.config/fish/fish_plugins" 2>/dev/null; then
			success "Hydro prompt listed in fish_plugins"
			hydro_listed=1
		else
			warn "Hydro prompt not listed in fish_plugins (expected jorgebucaran/hydro)"
		fi
	fi

	# Prompt conflict checks:
	# - Hydro installs its own `fish_prompt.fish`, so the file existing is expected when Hydro is installed.
	# - We only warn if `fish_prompt.fish` exists and does NOT look like Hydro's implementation.
	if [[ -f "$HOME/.config/fish/functions/fish_prompt.fish" ]]; then
		if grep -Eq '^[[:space:]]*function[[:space:]]+fish_prompt([[:space:]]|$).*--description[[:space:]]+Hydro([[:space:]]|$)' \
			"$HOME/.config/fish/functions/fish_prompt.fish" 2>/dev/null; then
			success "Hydro fish_prompt.fish detected"
		else
			warn "Non-Hydro fish_prompt.fish detected (will override Hydro). Consider renaming to fish_prompt.fish.backup"
		fi
	else
		if [[ $hydro_listed -eq 1 ]]; then
			warn "Hydro is listed but not installed yet. Run: ./scripts/bootstrap_fish_plugins.sh (or: fish -lc 'fisher update')"
		fi
	fi

	# Hydro doesn't ship a right prompt file by default; a `fish_right_prompt.fish` is likely user-defined.
	if [[ -f "$HOME/.config/fish/functions/fish_right_prompt.fish" ]]; then
		log "Custom fish_right_prompt.fish detected (right-side prompt). If undesired, consider renaming to fish_right_prompt.fish.backup"
	fi
fi

# 3. Cursor Configuration
echo ""
echo "== Cursor IDE Configuration =="
verify_dir_link "$HOME/.cursor" "$REPO_ROOT/.cursor" "$HOME/.cursor" || ((++failures))

# 4. VS Code Configuration
echo ""
echo "== VS Code Configuration =="
verify_dir_link "$HOME/.vscode" "$REPO_ROOT/.vscode" "$HOME/.vscode" || ((++failures))

# 5. Git Configuration (if exists)
echo ""
echo "== Git Configuration =="
if [[ -e "$REPO_ROOT/configs/.gitconfig" || -L "$REPO_ROOT/configs/.gitconfig" ]]; then
	verify_file_link "$HOME/.gitconfig" "$REPO_ROOT/configs/.gitconfig" "$HOME/.gitconfig" || ((++failures))
	verify_file_link \
		"$HOME/.config/git/commit-template.personal-config.txt" \
		"$REPO_ROOT/.gitmessage" \
		"$HOME/.config/git/commit-template.personal-config.txt" || ((++failures))
else
	log "No .gitconfig in repository (skipping)"
fi

# 6. Local Configuration (if exists)
echo ""
echo "== Local Configuration =="
if [[ -e "$REPO_ROOT/configs/.local" || -L "$REPO_ROOT/configs/.local" ]]; then
	verify_dir_link "$HOME/.local" "$REPO_ROOT/configs/.local" "$HOME/.local" || ((++failures))
else
	log "No .local directory in repository (skipping)"
fi

echo ""
echo "=========================================="
if ((failures > 0)); then
	error "$failures configuration symlink check(s) failed."
	printf '%s\n' 'To fix issues, run: ./scripts/sync_all_configs.sh' >&2
	exit 1
fi
success "All configuration symlinks verified successfully!"
echo "=========================================="
