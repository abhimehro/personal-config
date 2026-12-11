#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=maintenance/lib/destructive_ops.sh
source "$SCRIPT_DIR/../lib/destructive_ops.sh"
destructive_parse_preview_args "$@"
destructive_normalize_dry_run

clean_dev_caches() {
	local derived_data="$HOME/Library/Developer/Xcode/DerivedData"
	local extensions="$HOME/.vscode/extensions"
	if command -v go >/dev/null 2>&1; then
		if destructive_is_dry_run; then
			destructive_dry_run_log "Would run go clean -modcache"
		elif go clean -modcache 2>/dev/null; then
			echo "   Go module cache cleaned"
		else
			echo "   Go module cache cleanup failed" >&2
		fi
	fi
	if [[ -d $derived_data ]]; then
		destructive_rm_rf "$derived_data"/* || true
	fi
	if [[ -d $extensions ]]; then
		destructive_find_delete "$extensions" -type f -name '*.log' >/dev/null
	fi
}

if destructive_is_dry_run; then
	destructive_dry_run_log "Skipping package updates during preview"
	clean_dev_caches
	exit 0
fi

echo "⚙️ Starting Dev Environment Maintenance..."
echo "========================================"

echo "📦 Updating package managers..."

# npm
if command -v npm &>/dev/null; then
	echo "🟢 Updating npm and global packages..."
	was_gitnexus_rc=0
	if npm list -g gitnexus 2>/dev/null | grep -Eq '1\.6\.13-rc|@rc'; then
		was_gitnexus_rc=1
	fi
	npm update -g 2>/dev/null || true
	if [[ $was_gitnexus_rc -eq 1 ]]; then
		npm install --ignore-scripts -g gitnexus@1.6.13-rc.38 2>/dev/null || true
	fi
	npm_outdated=$(npm outdated -g --depth=0 2>/dev/null | wc -l | xargs)
	echo "   npm: Updated global packages ($npm_outdated were outdated)"
else
	echo "   npm: Not installed"
fi

# yarn
if command -v yarn &>/dev/null; then
	echo "🧶 Updating yarn..."
	yarn global upgrade 2>/dev/null || true
	echo "   yarn: Global packages updated"
else
	echo "   yarn: Not installed"
fi

# pip
if command -v pip3 &>/dev/null; then
	echo "🐍 Updating pip packages..."
	pip3 list --outdated --format=freeze 2>/dev/null | grep -v '^\-e' | cut -d = -f 1 | xargs -n1 pip3 install -U 2>/dev/null || true
	pip_outdated=$(pip3 list --outdated 2>/dev/null | wc -l | xargs)
	echo "   pip: Updated packages ($pip_outdated were outdated)"
else
	echo "   pip3: Not installed"
fi

# gems
if command -v gem &>/dev/null; then
	echo "💎 Updating Ruby gems..."
	gem update --system 2>/dev/null || true
	gem update 2>/dev/null || true
	echo "   gems: Updated"
else
	echo "   gem: Not installed"
fi

# rust
if command -v rustup &>/dev/null; then
	echo "🦀 Updating Rust..."
	rustup update 2>/dev/null || true
	echo "   Rust: Updated"
else
	echo "   rustup: Not installed"
fi

echo ""
echo "🔧 Cleaning development caches..."

clean_dev_caches

echo ""
echo "🔍 Development environment health check..."
tools=("git" "node" "python3" "code" "docker")
for tool in "${tools[@]}"; do
	if command -v "$tool" &>/dev/null; then
		version=$(command "$tool" --version 2>/dev/null | head -1)
		echo "   ✅ $tool: $version"
	else
		echo "   ❌ $tool: Not installed"
	fi
done

echo ""
echo "========================================"
echo "✅ Dev environment maintenance complete!"
echo "🕐 Completed at: $(date)"
