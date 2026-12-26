#!/usr/bin/env bash
# ============================================================================
# sync-launchagents.sh — stow-style installer for personal-config LaunchAgents
# ----------------------------------------------------------------------------
# Renders LaunchAgent templates from the personal-config repo into
# ~/Library/LaunchAgents, then unloads + reloads each one via launchctl.
#
# Why copy instead of symlink?
#   - Mole's orphan/stale heuristics (clean_orphaned_app_data, hints.sh) flag
#     broken symlinks as "stale login items" and may delete the symlink.
#   - launchctl bootstrap occasionally errors out (EIO 5) when the plist is a
#     dangling or recently re-pointed symlink.
#   - Real files survive `mo purge`, Time Machine restores, and macOS upgrades.
#
# Design:
#   - Sources: media-streaming/launchd/ and launch-agents/ in this checkout
#   - Each rendered plist is checksummed; only changed/new ones get redeployed.
#   - Existing entries are bootout'd cleanly before the new copy is bootstrap'd.
#   - Stale plists in ~/Library/LaunchAgents that match com.speedybee.* but no
#     longer exist in the repo are reported (and removed with --prune).
#
# Usage:
#   sync-launchagents.sh                 # sync all, idempotent
#   sync-launchagents.sh --dry-run       # show what would change, no writes
#   sync-launchagents.sh --prune         # also remove orphan plists in dest
#   sync-launchagents.sh --force         # redeploy even if checksums match
#   sync-launchagents.sh --preserve-suspension  # first sync after legacy gaming-mode on
#   sync-launchagents.sh --verbose       # extra logging
#   sync-launchagents.sh --status        # just print current state
#   sync-launchagents.sh --media-only    # install only media agents (no pruning)
#   sync-launchagents.sh com.speedybee.media.server  # sync a single label
# ============================================================================

set -euo pipefail

# ── Config ─────────────────────────────────────────────────────────────────
# The command is also installed as a symlink in ~/.local/bin.
script="${BASH_SOURCE[0]}"
while [[ -L $script ]]; do
	link="$(readlink "$script")"
	case "$link" in
	/*) script="$link" ;;
	*) script="$(dirname "$script")/$link" ;;
	esac
done
REPO_ROOT="$(cd "${REPO_ROOT:-$(dirname "$script")/../..}" && pwd -P)"
readonly REPO_ROOT
readonly DEST_DIR="$HOME/Library/LaunchAgents"
readonly LOG_DIR="$HOME/Library/Logs"
readonly STATE_DIR="$HOME/.local/state/sync-launchagents"
readonly STATE_FILE="$STATE_DIR/manifest.tsv"
readonly SUSPENSION_DIR="$STATE_DIR/gaming-mode.suspended" # shared with gaming-mode.sh
readonly LABEL_PREFIX_FILTER="com.speedybee." # for --prune scoping
readonly SYNC_LABEL="com.speedybee.sync-launchagents"

# ── Colors ─────────────────────────────────────────────────────────────────
if [[ -t 1 ]]; then
	readonly C_GREEN=$'\033[32m'
	readonly C_YELLOW=$'\033[33m'
	readonly C_RED=$'\033[31m'
	readonly C_GRAY=$'\033[90m'
	readonly C_BOLD=$'\033[1m'
	readonly C_RESET=$'\033[0m'
else
	readonly C_GREEN="" C_YELLOW="" C_RED="" C_GRAY="" C_BOLD="" C_RESET=""
fi

# ── Flags ──────────────────────────────────────────────────────────────────
DRY_RUN=false
PRUNE=false
FORCE=false
PRESERVE_SUSPENSION=false
VERBOSE=false
STATUS_ONLY=false
MEDIA_ONLY=false
ONLY_LABEL=""

usage() {
	sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'
	exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
	case "$1" in
	--dry-run | -n) DRY_RUN=true ;;
	--prune) PRUNE=true ;;
	--force | -f) FORCE=true ;;
	--preserve-suspension) PRESERVE_SUSPENSION=true ;;
	--verbose | -v) VERBOSE=true ;;
	--status | -s) STATUS_ONLY=true ;;
	--media-only) MEDIA_ONLY=true ;;
	-h | --help) usage 0 ;;
	com.*) ONLY_LABEL="$1" ;;
	*)
		printf '%sUnknown argument:%s %s\n' "$C_RED" "$C_RESET" "$1" >&2
		usage 2
		;;
	esac
	shift
done

# ── Logging helpers ────────────────────────────────────────────────────────
log() { printf '%s%s%s %s\n' "$C_GRAY" "[$(date '+%H:%M:%S')]" "$C_RESET" "$*"; }
info() { log "${C_BOLD}$*${C_RESET}"; }
ok() { log "${C_GREEN}✓${C_RESET} $*"; }
warn() { log "${C_YELLOW}⚠${C_RESET} $*"; }
err() { log "${C_RED}✗${C_RESET} $*" >&2; }
dbg() { [[ $VERBOSE == "true" ]] && log "${C_GRAY}· $*${C_RESET}" || true; }
dry() { [[ $DRY_RUN == "true" ]] && printf '%s[DRY-RUN]%s ' "$C_YELLOW" "$C_RESET" || true; }

# ── Sanity ─────────────────────────────────────────────────────────────────
[[ "$(uname -s)" == "Darwin" ]] || {
	err "macOS only."
	exit 1
}
command -v launchctl >/dev/null || {
	err "launchctl missing."
	exit 1
}
command -v plutil >/dev/null || {
	err "plutil missing."
	exit 1
}
command -v shasum >/dev/null || {
	err "shasum missing."
	exit 1
}

if [[ $MEDIA_ONLY == "true" && $PRUNE == "true" ]]; then
	err "--media-only cannot be combined with --prune."
	exit 2
fi
if [[ $PRESERVE_SUSPENSION == "true" && ( $FORCE == "true" || $STATUS_ONLY == "true" ) ]]; then
	err "--preserve-suspension cannot be combined with --force or --status."
	exit 2
fi
SRC_DIRS=("$REPO_ROOT/media-streaming/launchd")
if [[ $MEDIA_ONLY != "true" ]]; then
	SRC_DIRS+=("$REPO_ROOT/launch-agents")
fi

UID_NUM="$(id -u)"
DOMAIN="gui/$UID_NUM"

# Gaming Mode intentionally boots these out. Refresh the installed plists,
# but don't resume the jobs unless --force is set or the stack is already up.
readonly GAMING_MODE_LABELS=(
	com.speedybee.jellyfin
	com.speedybee.media.renamer
	com.speedybee.media.server
	com.speedybee.media.mount
	com.speedybee.media.mount-watchdog
)

is_gaming_mode_label() {
	local candidate="$1" label
	for label in "${GAMING_MODE_LABELS[@]}"; do
		[[ $candidate == "$label" ]] && return 0
	done
	return 1
}

# ── Discover source plists ─────────────────────────────────────────────────
declare -a SRC_PLISTS=()
for d in "${SRC_DIRS[@]}"; do
	[[ -d $d ]] || {
		dbg "skipping missing source dir: $d"
		continue
	}
	while IFS= read -r -d '' f; do
		SRC_PLISTS+=("$f")
	done < <(find "$d" -maxdepth 1 -type f -name '*.plist' -print0 2>/dev/null)
done

if [[ ${#SRC_PLISTS[@]} -eq 0 ]]; then
	err "No source plists found in: ${SRC_DIRS[*]}"
	exit 1
fi

# Optional single-label filter
if [[ -n $ONLY_LABEL ]]; then
	declare -a FILTERED=()
	for p in "${SRC_PLISTS[@]}"; do
		[[ "$(basename "$p")" == "${ONLY_LABEL}.plist" ]] && FILTERED+=("$p")
	done
	if [[ ${#FILTERED[@]} -eq 0 ]]; then
		err "Label not found in repo: $ONLY_LABEL"
		exit 1
	fi
	SRC_PLISTS=("${FILTERED[@]}")
fi

# ── Helpers ────────────────────────────────────────────────────────────────
plist_label() {
	local p="$1" label
	label="$(plutil -extract Label raw "$p" 2>/dev/null || true)"
	[[ -z $label ]] && label="$(basename "$p" .plist)"
	printf '%s' "$label"
}

sum_file() { shasum -a 256 "$1" 2>/dev/null | awk '{print $1}'; }

is_loaded() { launchctl print "$DOMAIN/$1" >/dev/null 2>&1; }

current_pid() {
	launchctl list 2>/dev/null | awk -v l="$1" '$3==l {print $1}'
}

last_exit() {
	launchctl list 2>/dev/null | awk -v l="$1" '$3==l {print $2}'
}

unload_label() {
	local label="$1"
	if is_loaded "$label"; then
		dbg "bootout $DOMAIN/$label"
		launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
		# Give launchd a moment to release the label
		local i=0
		while is_loaded "$label" && [[ $i -lt 10 ]]; do
			sleep 0.2
			i=$((i + 1))
		done
	fi
	launchctl remove "$label" 2>/dev/null || true
}

bootstrap_label() {
	local label="$1" plist="$2"
	if launchctl bootstrap "$DOMAIN" "$plist" 2>/dev/null; then
		launchctl enable "$DOMAIN/$label" 2>/dev/null || true
		return 0
	fi

	# If launchd reports the label as already loaded after bootout, do not use
	# legacy `load -w`; that can leave the old job definition active. Remove it,
	# wait briefly, then retry bootstrap from the copied plist.
	warn "bootstrap failed for $label, removing stale label and retrying"
	launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
	launchctl remove "$label" 2>/dev/null || true
	sleep 1
	if launchctl bootstrap "$DOMAIN" "$plist" 2>/dev/null; then
		launchctl enable "$DOMAIN/$label" 2>/dev/null || true
		return 0
	fi

	warn "bootstrap retry failed for $label; retrying with legacy load -w"
	launchctl load -w "$plist" 2>/dev/null
}

# ── Status mode ────────────────────────────────────────────────────────────
print_status() {
	printf '%s%-42s %-10s %-10s %-8s %s%s\n' \
		"$C_BOLD" "LABEL" "PID" "LAST_EXIT" "LOADED" "SOURCE" "$C_RESET"
	for src in "${SRC_PLISTS[@]}"; do
		local label pid lex loaded
		label="$(plist_label "$src")"
		pid="$(current_pid "$label")"
		pid="${pid:--}"
		lex="$(last_exit "$label")"
		lex="${lex:--}"
		if is_loaded "$label"; then loaded="${C_GREEN}yes${C_RESET}"; else loaded="${C_RED}no${C_RESET} "; fi
		printf '%-42s %-10s %-10s %-17s %s\n' \
			"$label" "$pid" "$lex" "$loaded" "${src/#$HOME/~}"
	done
}

if [[ $STATUS_ONLY == "true" ]]; then
	info "LaunchAgent status"
	print_status
	exit 0
fi

# ── Main sync loop ─────────────────────────────────────────────────────────
command -v python3 >/dev/null || {
	err "Python 3 is required to render LaunchAgents."
	exit 1
}
if [[ $DRY_RUN != "true" ]]; then
	mkdir -p "$DEST_DIR" "$LOG_DIR/maintenance" "$STATE_DIR"
	# Only migrate on request: a failed first bootstrap also leaves unloaded plists.
	if [[ $PRESERVE_SUSPENSION == "true" ]]; then
		mkdir -p "$SUSPENSION_DIR"
	fi
fi
info "Syncing ${#SRC_PLISTS[@]} LaunchAgent(s) from personal-config → $DEST_DIR"
[[ $DRY_RUN == "true" ]] && warn "Dry-run mode: no writes, no launchctl mutations."

declare -i installed=0 updated=0 unchanged=0 failed=0
render_dir="$(mktemp -d 2>/dev/null || mktemp -d -t 'sync-launchagents')"
rendered="$render_dir/rendered.plist"
tmp_manifest="$render_dir/manifest.tsv"
: >"$tmp_manifest"
trap 'rm -f "$rendered" "$tmp_manifest"; rmdir "$render_dir"' EXIT

for src in "${SRC_PLISTS[@]}"; do
	label="$(plist_label "$src")"
	fname="$(basename "$src")"
	dst="$DEST_DIR/$fname"

	# Both the legacy and current login agent invoke --prune. A bootout here
	# would kill the sync before it can finish; use a manual sync to update it.
	if [[ $PRUNE == "true" && $fname == "$SYNC_LABEL.plist" ]]; then
		info "leaving $SYNC_LABEL unchanged during prune; sync it manually to update"
		unchanged+=1
		continue
	fi

	# Validate the rendered output before changing any jobs or installed plists.
	if ! python3 "$REPO_ROOT/scripts/render_launchagent.py" "$src" >"$rendered" ||
		! plutil -lint "$rendered" >/dev/null 2>&1; then
		err "render/lint failed, skipping: $label ($src)"
		failed+=1
		continue
	fi

	src_sum="$(sum_file "$rendered")"
	dst_sum=""
	dst_kind="absent"

	if [[ -L $dst ]]; then
		dst_kind="symlink"
		if [[ -e $dst ]]; then
			dst_sum="$(sum_file "$dst")"
		fi
	elif [[ -f $dst ]]; then
		dst_kind="file"
		dst_sum="$(sum_file "$dst")"
	fi

	needs_install=false
	if [[ $FORCE == "true" ]]; then
		needs_install=true
		action="force"
	elif [[ $dst_kind == "absent" ]]; then
		needs_install=true
		action="install"
	elif [[ $dst_kind == "symlink" ]]; then
		needs_install=true
		action="convert-symlink-to-file"
	elif [[ $src_sum != "$dst_sum" ]]; then
		needs_install=true
		action="update"
	else
		action="unchanged"
	fi
	keep_unloaded=false
	if [[ $FORCE != "true" && ( -d $SUSPENSION_DIR || $PRESERVE_SUSPENSION == "true" ) ]] &&
		is_gaming_mode_label "$label" && ! is_loaded "$label"; then
		keep_unloaded=true
	fi

	printf '%s%-32s%s [%s] %s\n' "$C_BOLD" "$label" "$C_RESET" "$dst_kind" "$action"
	printf '  %s%s%s → %s%s%s\n' \
		"$C_GRAY" "${src/#$HOME/~}" "$C_RESET" \
		"$C_GRAY" "${dst/#$HOME/~}" "$C_RESET"

	if ! "$needs_install" && [[ $keep_unloaded == "true" ]]; then
		info "skip bootstrap-missing $label (gaming mode active; use --force to load)"
		unchanged+=1
		printf '%s\t%s\t%s\tskip-gaming-mode\n' "$label" "$src_sum" "$dst" >>"$tmp_manifest"
		continue
	fi
	if ! "$needs_install"; then
		if [[ $DRY_RUN == "true" ]]; then
			if is_loaded "$label"; then
				unchanged+=1
			else
				warn "would bootstrap unchanged-but-unloaded $label"
				updated+=1
			fi
			continue
		fi
		if is_loaded "$label"; then
			unchanged+=1
			printf '%s\t%s\t%s\tunchanged\n' "$label" "$src_sum" "$dst" >>"$tmp_manifest"
			continue
		fi
		info "file unchanged but not loaded; bootstrapping $label"
		xattr -d com.apple.quarantine "$dst" 2>/dev/null || true
		if bootstrap_label "$label" "$dst"; then
			ok "bootstrapped missing $label"
			updated+=1
			printf '%s\t%s\t%s\tbootstrap-missing\n' "$label" "$src_sum" "$dst" >>"$tmp_manifest"
		else
			err "bootstrap-missing failed: $label"
			failed+=1
		fi
		continue
	fi

	if [[ $DRY_RUN == "true" ]]; then
		if [[ $keep_unloaded == "true" ]]; then
			info "would replace $label without bootstrapping (gaming mode active)"
		else
			dbg "would unload, replace, and bootstrap $label"
		fi
		[[ $action == "install" ]] && installed+=1 || updated+=1
		continue
	fi

	# Stop only the specific launchd job, not processes matching a path regex.
	if [[ $keep_unloaded != "true" ]]; then
		unload_label "$label"
	fi

	# 2. Replace destination with a real file copy (overwriting symlink if any)
	rm -f "$dst"
	if ! cp -f "$rendered" "$dst"; then
		err "copy failed: $src → $dst"
		failed+=1
		continue
	fi
	chmod 644 "$dst"
	xattr -d com.apple.quarantine "$dst" 2>/dev/null || true

	if [[ $keep_unloaded == "true" ]]; then
		ok "updated file for $label without bootstrapping (gaming mode active)"
		[[ $action == "install" ]] && installed+=1 || updated+=1
		printf '%s\t%s\t%s\t%s-suspended\n' "$label" "$src_sum" "$dst" "$action" >>"$tmp_manifest"
		continue
	fi

	# 3. Bootstrap fresh
	if bootstrap_label "$label" "$dst"; then
		ok "deployed $label (action=$action)"
		[[ $action == "install" ]] && installed+=1 || updated+=1
		printf '%s\t%s\t%s\t%s\n' "$label" "$src_sum" "$dst" "$action" >>"$tmp_manifest"
	else
		err "bootstrap failed: $label — file copied but service not loaded"
		failed+=1
	fi
done

# ── Prune orphan plists in destination ─────────────────────────────────────
if [[ $PRUNE == "true" ]]; then
	info "Pruning orphan ${LABEL_PREFIX_FILTER}*.plist entries in $DEST_DIR"
	while IFS= read -r -d '' dst; do
		fname="$(basename "$dst")"
		[[ $fname == "$SYNC_LABEL.plist" ]] && continue
		# Is there a source plist with the same name?
		found=false
		for d in "${SRC_DIRS[@]}"; do
			[[ -f "$d/$fname" ]] && {
				found=true
				break
			}
		done
		if "$found"; then
			dbg "keep (has source): $fname"
			continue
		fi

		label="${fname%.plist}"
		# Only prune if the file is broken (symlink to nowhere) or matches our prefix
		is_broken_symlink=false
		[[ -L $dst && ! -e $dst ]] && is_broken_symlink=true

		if "$is_broken_symlink" || [[ $label == ${LABEL_PREFIX_FILTER}* ]]; then
			warn "orphan: $fname (no source in repo)"
			if [[ $DRY_RUN == "true" ]]; then
				dry
				echo "would unload + remove $fname"
				continue
			fi
			unload_label "$label"
			rm -f "$dst"
			ok "pruned $fname"
		fi
	done < <(find "$DEST_DIR" -maxdepth 1 \( -type f -o -type l \) -name "${LABEL_PREFIX_FILTER}*.plist" -print0 2>/dev/null)
fi

# A scoped install has only a partial inventory. Keep the last full manifest.
if [[ $DRY_RUN != "true" && $MEDIA_ONLY != "true" && -z $ONLY_LABEL ]]; then
	mv -f "$tmp_manifest" "$STATE_FILE"
	dbg "manifest written: $STATE_FILE"
fi

# ── Summary ────────────────────────────────────────────────────────────────
echo
info "Summary"
printf '  installed: %s%d%s\n' "$C_GREEN" "$installed" "$C_RESET"
printf '  updated:   %s%d%s\n' "$C_GREEN" "$updated" "$C_RESET"
printf '  unchanged: %s%d%s\n' "$C_GRAY" "$unchanged" "$C_RESET"
printf '  failed:    %s%d%s\n' "$C_RED" "$failed" "$C_RESET"
echo
info "Post-sync status"
print_status

exit $((failed > 0 ? 1 : 0))
