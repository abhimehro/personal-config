#!/usr/bin/env bash
#
# Sync Zsh Config - Track local Zsh configuration in the repository
# Creates backup, copies to repo, and establishes symlink
#
# Usage: ./scripts/sync_zsh_config.sh [--no-symlink] [--extract-only]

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

# Paths
LOCAL_ZSHRC="$HOME/.zshrc"
REPO_ZSHRC="$REPO_ROOT/configs/.zshrc"
ENHANCEMENTS_FILE="$REPO_ROOT/configs/.zshrc.enhancements.md"

# Options
CREATE_SYMLINK=1
EXTRACT_ONLY=0
DRY_RUN=0

# Parse arguments
while [[ $# -gt 0 ]]; do
	case "$1" in
	--no-symlink)
		CREATE_SYMLINK=0
		shift
		;;
	--extract-only)
		EXTRACT_ONLY=1
		shift
		;;
	-h | --help)
		cat <<'EOF'
Usage: sync_zsh_config.sh [OPTIONS]

Track local Zsh configuration in the repository.

Options:
  --no-symlink     Copy config without creating symlink
  --extract-only   Only extract enhancements, don't modify files
  -h, --help       Show this help message

Operations:
  1. Backs up existing repo .zshrc (if any)
  2. Copies ~/.zshrc to configs/.zshrc
  3. Creates symlink ~/.zshrc -> configs/.zshrc (unless --no-symlink)
  4. Extracts portable enhancements for Fish review

Examples:
  ./scripts/sync_zsh_config.sh              # Full sync with symlink
  ./scripts/sync_zsh_config.sh --no-symlink # Copy only, no symlink
  ./scripts/sync_zsh_config.sh --extract-only # Just extract enhancements
EOF
		exit 0
		;;
	*)
		error "Unknown option: $1"
		exit 1
		;;
	esac
done

echo ""
echo "=========================================="
echo "Syncing Zsh Configuration to Repository"
echo "=========================================="
echo ""

# Inspect ownership before following a local symlink to import its contents.
link_target=''
if [[ -L $LOCAL_ZSHRC ]]; then
	link_target=$(config_read_owned_link "$LOCAL_ZSHRC" && printf '.')
fi
if [[ ! -f $LOCAL_ZSHRC || ! -r $LOCAL_ZSHRC ]]; then
	error "Local .zshrc is missing or unreadable: $LOCAL_ZSHRC"
	exit 1
fi
if [[ -e $REPO_ZSHRC || -L $REPO_ZSHRC ]]; then
	config_require_target "$REPO_ZSHRC" file
fi

# Check the leaf (without dereferencing) and the resolved file identity.
zsh_source_fingerprint() {
	local source_path="${1:-$LOCAL_ZSHRC}" leaf resolved current_link=''
	if ! leaf=$(config_link_identity "$source_path"); then
		error "Local .zshrc is missing or unreadable: $source_path"
		return 1
	fi
	if [[ -L $source_path ]]; then
		current_link=$(config_read_owned_link "$source_path" && printf '.') || return 1
	elif [[ ${leaf%%:*} != "$EUID" ]]; then
		error "Cannot verify local .zshrc ownership for current user: $source_path"
		return 1
	fi
	if [[ $current_link != "$link_target" ]]; then
		error "Local .zshrc symlink changed during sync: $source_path"
		return 1
	fi
	if [[ ! -f $source_path || ! -r $source_path ]]; then
		error "Local .zshrc is missing or unreadable: $source_path"
		return 1
	fi
	if ! resolved=$(stat -Lc '%u:%d:%i' "$source_path" 2>/dev/null || stat -Lf '%u:%d:%i' "$source_path" 2>/dev/null) ||
		[[ $(config_link_identity "$source_path") != "$leaf" ]]; then
		error "Local .zshrc changed or became unreadable: $source_path"
		return 1
	fi
	# Owning a link does not establish ownership of the shell code it refers to.
	if [[ ${resolved%%:*} != "$EUID" ]]; then
		error "Cannot verify resolved .zshrc ownership for current user: $source_path"
		return 1
	fi
	printf '%s\n%s\n' "$leaf" "$resolved"
}

verify_zsh_source() {
	local expected="$1" source_path="${2:-$LOCAL_ZSHRC}" current
	current=$(zsh_source_fingerprint "$source_path") || return 1
	if [[ $current != "$expected" ]]; then
		error "Local .zshrc or its resolved file changed during sync: $source_path"
		return 1
	fi
}

verify_zsh_import() {
	local expected="$1" reference="$2" source_path="${3:-$LOCAL_ZSHRC}"
	verify_zsh_source "$expected" "$source_path" || return 1
	# Identity checks alone miss in-place edits and a transient link redirect
	# that was undone. Compare the bytes and then recheck the source identity.
	if ! cmp -s "$source_path" "$reference"; then
		error "Local .zshrc contents changed during sync: $source_path"
		return 1
	fi
	verify_zsh_source "$expected" "$source_path"
}

backup_zsh_config() {
	local backup_path
	# Reserve a unique, private backup; do not write to a predictable pathname
	# that could already contain a previous backup or a symlink.
	backup_path=$(mktemp "${REPO_ZSHRC}.backup.$(date +%Y%m%d_%H%M%S).XXXXXXXX") || return 1
	log "Backing up existing repo .zshrc to: $backup_path"
	if ! cp "$REPO_ZSHRC" "$backup_path"; then
		rm -f -- "$backup_path"
		return 1
	fi
	success "Backup created"
}

# =============================================================================
# Steps 1–3: Stage and publish the verified import, then optionally relink.
# =============================================================================
import_zsh_config() (
	local expected="$1" mode
	verify_zsh_source "$expected" || exit 1
	# SECURITY: Copy into a private file alongside the repo config. A rejected
	# source must never reach the tracked shell startup file, even in copy-only mode.
	staged=$(mktemp "${REPO_ZSHRC}.stage.XXXXXXXX") || exit 1
	trap 'rm -f -- "$staged"' EXIT
	cp -L "$LOCAL_ZSHRC" "$staged"
	verify_zsh_import "$expected" "$staged" || exit 1
	if [[ -e $REPO_ZSHRC || -L $REPO_ZSHRC ]]; then
		config_require_target "$REPO_ZSHRC" file
		backup_zsh_config || exit 1
		# Preserve the existing config's mode, but only after source validation.
		mode=$(stat -c '%a' "$REPO_ZSHRC" 2>/dev/null || stat -f '%Lp' "$REPO_ZSHRC" 2>/dev/null)
		chmod "$mode" "$staged"
	fi
	verify_zsh_import "$expected" "$staged" || exit 1
	mv -f "$staged" "$REPO_ZSHRC"
	trap - EXIT
	success "Copied to: $REPO_ZSHRC"
	if [[ $CREATE_SYMLINK -eq 1 ]]; then
		verify_zsh_import "$expected" "$REPO_ZSHRC" || exit 1
		config_sync_link "$LOCAL_ZSHRC" "$REPO_ZSHRC" file '' backup verify_zsh_import "$expected"
	fi
)

expected_source=$(zsh_source_fingerprint)
ALREADY_SYNCED=0
if [[ $LOCAL_ZSHRC -ef $REPO_ZSHRC ]]; then
	# A relative or otherwise equivalent link already points at the repo file.
	# Replacing that file would invalidate our own source identity check.
	verify_zsh_import "$expected_source" "$REPO_ZSHRC" || exit 1
	ALREADY_SYNCED=1
	if [[ $link_target == "$REPO_ZSHRC"$'\n.' ]]; then
		config_verify_link "$LOCAL_ZSHRC" "$REPO_ZSHRC" file
	elif [[ $CREATE_SYMLINK -eq 1 && $EXTRACT_ONLY -eq 0 && ! $HOME -ef ${REPO_ZSHRC%/*} ]]; then
		# Do not replace the repository entry itself if HOME aliases configs/.
		config_require_perl
		config_sync_link "$LOCAL_ZSHRC" "$REPO_ZSHRC" file '' backup verify_zsh_import "$expected_source"
	fi
	success "Local .zshrc already resolves to the repository file"
elif [[ $EXTRACT_ONLY -eq 0 ]]; then
	if [[ -n $link_target ]]; then
		warn "Local .zshrc is symlinked to a different location"
	fi
	if [[ $CREATE_SYMLINK -eq 1 ]]; then
		config_require_perl
	fi
	import_zsh_config "$expected_source"
fi

# =============================================================================
# Step 4: Extract portable enhancements for Fish review
# =============================================================================
log "Extracting portable enhancements for Fish porting..."

# Read the config content (from repo if available, otherwise local)
if [[ -f $REPO_ZSHRC ]]; then
	config_source="$REPO_ZSHRC"
else
	config_source="$LOCAL_ZSHRC"
fi

{
	cat <<'HEADER'
# Zsh Configuration Enhancements - Fish Porting Guide

This file documents portable patterns from `.zshrc` that can be ported to Fish shell.

## Source Configuration

HEADER
	echo "- **Source**: \`$config_source\`"
	echo "- **Generated**: $(date '+%Y-%m-%d %H:%M:%S')"
	echo ""

	cat <<'INTRO'
## Porting Reference

| Zsh/Bash Pattern | Fish Equivalent |
|------------------|-----------------|
| `export PATH="$PATH:dir"` | `fish_add_path --global --append dir` |
| `export VAR=value` | `set -gx VAR value` |
| `alias foo='bar'` | `alias foo='bar'` |
| `source <(tool init bash)` | `tool init fish \| source` |
| `source file` | `source file` |
| `if [ -f file ]; then` | `if test -f file` |

---

## Extracted Patterns

INTRO

	echo "### PATH Modifications"
	echo '```bash'
	# shellcheck disable=SC2016
	grep -E '^export PATH=|^PATH=|\$PATH' "$config_source" 2>/dev/null || echo "# (none found)"
	echo '```'
	echo ""

	echo "**Fish equivalent:**"
	echo '```fish'
	# Parse and convert PATH additions
	while IFS= read -r line; do
		# Extract path additions like $PATH:dir or dir:$PATH
		if [[ $line =~ \$HOME/([^:\"\']+) ]]; then
			dir="${BASH_REMATCH[1]}"
			echo "fish_add_path --global \$HOME/$dir"
		elif [[ $line =~ /([^:\"\']+) ]] && [[ ! $line =~ \$PATH ]]; then
			echo "# Check: $line"
		fi
	done < <(grep -E 'PATH=' "$config_source" 2>/dev/null || true)
	echo '```'
	echo ""

	echo "### Environment Variables"
	echo '```bash'
	grep -E '^export [A-Z_]+=' "$config_source" 2>/dev/null | grep -v '^export PATH' || echo "# (none found)"
	echo '```'
	echo ""

	echo "### Tool Initializations"
	echo '```bash'
	grep -E '(chruby|rbenv|pyenv|nvm|conda|brew|eval|source.*/opt)' "$config_source" 2>/dev/null || echo "# (none found)"
	echo '```'
	echo ""

	# Specific tool conversion suggestions
	if grep -q 'chruby' "$config_source" 2>/dev/null; then
		cat <<'CHRUBY'
**Fish equivalent for chruby:**
```fish
# Add to config.fish or create functions/chruby.fish
if test -f /opt/homebrew/opt/chruby-fish/share/chruby/chruby.fish
    source /opt/homebrew/opt/chruby-fish/share/chruby/chruby.fish
end

if test -f /opt/homebrew/opt/chruby-fish/share/chruby/auto.fish
    source /opt/homebrew/opt/chruby-fish/share/chruby/auto.fish
end

# Set default Ruby version
chruby ruby-3.4.7
```

> **Note**: Install chruby-fish via `brew install chruby-fish`

CHRUBY
	fi

	if grep -q 'pyenv' "$config_source" 2>/dev/null; then
		cat <<'PYENV'
**Fish equivalent for pyenv:**
```fish
if type -q pyenv
    pyenv init - | source
end
```

PYENV
	fi

	if grep -q 'nvm' "$config_source" 2>/dev/null; then
		cat <<'NVM'
**Fish equivalent for nvm:**
```fish
# Consider using nvm.fish or fnm instead
# Install: fisher install jorgebucaran/nvm.fish
# Or: brew install fnm && fnm env --use-on-cd | source
```

NVM
	fi

	echo "### Aliases"
	echo '```bash'
	grep -E '^alias ' "$config_source" 2>/dev/null || echo "# (none found)"
	echo '```'
	echo ""

	cat <<'FOOTER'
---

## Next Steps

1. Review the patterns above
2. Add relevant Fish equivalents to `configs/.config/fish/config.fish`
3. Test with `source ~/.config/fish/config.fish` or `exec fish`
4. Commit changes to the repository

FOOTER
} >"$ENHANCEMENTS_FILE"

success "Enhancements documented in: $ENHANCEMENTS_FILE"

echo ""
echo "=========================================="
echo "Summary"
echo "=========================================="
echo ""

if [[ $EXTRACT_ONLY -eq 1 ]]; then
	log "Extraction complete (no files modified)"
elif [[ $ALREADY_SYNCED -eq 1 ]]; then
	success "Zsh configuration already in sync (no copy needed)"
else
	success "Zsh configuration synced to repository"
	if [[ $CREATE_SYMLINK -eq 1 ]]; then
		success "Symlink created: ~/.zshrc -> configs/.zshrc"
	else
		log "No symlink created (--no-symlink specified)"
	fi
fi

echo ""
log "Files:"
echo "  - Repository config: $REPO_ZSHRC"
echo "  - Enhancements doc:  $ENHANCEMENTS_FILE"
echo ""
log "Next steps:"
echo "  1. Review $ENHANCEMENTS_FILE for Fish porting candidates"
echo "  2. Add useful patterns to configs/.config/fish/config.fish"
echo "  3. Commit changes: git add configs/.zshrc configs/.zshrc.enhancements.md"
echo ""
