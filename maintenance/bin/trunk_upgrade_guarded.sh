#!/usr/bin/env bash

# Guarded Trunk upgrade: upgrades linters/tools/plugins/runtimes/CLI while
# enforcing the pinact 4.1.1 pin documented in .trunk/trunk.yaml.
#
# WHY: pinact v5 rejects the single-dash -format flag that trunk plugins
# v1.11.0 still passes via pinact_run.py. `trunk upgrade` ignores pin
# comments and bumps pinact anyway, so this script reverts it after
# upgrading. Verified 2026-11-03: pinact 5.0.2 errors "unknown flag: -format".
#
# USAGE:
#   trunk_upgrade_guarded.sh [repo_dir ...]   # defaults to all ~/dev Trunk repos
#   TRUNK_PINACT_VERSION=4.1.1 ...            # override pin target
#
# Behavior per repo:
#   1. Requires a clean .trunk/trunk.yaml (no unstaged changes) unless FORCE=1.
#   2. Runs `trunk upgrade -y --no-progress`.
#   3. Reverts any pinact version above the pin back to the pin.
#   4. Verifies the config parses via `trunk upgrade --dry-run`.
#   5. Commits ONLY .trunk/trunk.yaml (never sweeps untracked files).
#   6. Pushes to origin HEAD branch via gh credential helper (SSH-agent-safe).
#
# Exit codes: 0 all repos OK, 1 one or more repos failed.

set -euo pipefail

export HOME="${HOME:-/Users/speedybee}"
export PATH="${PATH:+$PATH:}$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

PINACT_PIN="${TRUNK_PINACT_VERSION:-4.1.1}"
DEV_ROOT="${TRUNK_DEV_ROOT:-$HOME/dev}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/maintenance}"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/trunk_upgrade_guarded.log"

git_origin_cmd() {
	local repo_dir="$1"
	shift
	local remote_url=""
	remote_url="$(git -C "$repo_dir" remote get-url origin 2>/dev/null || true)"
	if [[ $remote_url == git@github.com:* || $remote_url == ssh://git@github.com/* || $remote_url == https://github.com/* ]]; then
		git -C "$repo_dir" \
			-c 'credential.helper=!gh auth git-credential' \
			-c 'url.https://github.com/.insteadOf=git@github.com:' \
			-c 'url.https://github.com/.insteadOf=ssh://git@github.com/' \
			"$@"
	else
		git -C "$repo_dir" "$@"
	fi
}

is_only_prior_trunk_upgrade_commits() {
	local repo_dir="$1"
	local range="$2"
	local subj=""
	while IFS= read -r subj; do
		[[ -n $subj ]] || continue
		if [[ $subj != "chore(trunk): upgrade linters and tools, pin pinact at"* ]]; then
			return 1
		fi
	done < <(git -C "$repo_dir" log --format=%s "$range" 2>/dev/null)
	local changed_files=""
	changed_files="$(git -C "$repo_dir" log --format= --name-only "$range" 2>/dev/null | sed '/^$/d' | sort -u || true)"
	[[ $changed_files == ".trunk/trunk.yaml" ]]
}

log() {
	echo "$(date '+%Y-%m-%d %H:%M:%S') [INFO] [trunk-guard] $*" | tee -a "$LOG_FILE"
}

warn() {
	echo "$(date '+%Y-%m-%d %H:%M:%S') [WARN] [trunk-guard] $*" | tee -a "$LOG_FILE" >&2
}

fail() {
	echo "$(date '+%Y-%m-%d %H:%M:%S') [ERROR] [trunk-guard] $*" | tee -a "$LOG_FILE" >&2
}

# Discover Trunk repos: explicit args, else every ~/dev repo with .trunk/trunk.yaml.
if [[ $# -gt 0 ]]; then
	repos=("$@")
else
	repos=()
	for d in "$DEV_ROOT"/*/; do
		[[ -f "$d/.trunk/trunk.yaml" ]] && repos+=("$d")
	done
fi

[[ ${#repos[@]} -gt 0 ]] || {
	log "No Trunk repos found under $DEV_ROOT"
	exit 0
}

FAILED=()
SKIPPED=()

for repo in "${repos[@]}"; do
	repo="${repo%/}"
	name="$(basename "$repo")"
	log "=== $name: starting guarded upgrade ==="

	if [[ ! -d "$repo/.trunk" ]]; then
		fail "$name: no .trunk directory, skipping"
		FAILED+=("$name")
		continue
	fi

	# Require clean trunk.yaml unless FORCE=1.
	if [[ ${FORCE:-0} != "1" ]] && ! git -C "$repo" diff --quiet -- .trunk/trunk.yaml; then
		fail "$name: .trunk/trunk.yaml has unstaged changes (commit or stash first, or FORCE=1). Skipping."
		FAILED+=("$name")
		continue
	fi

	branch="$(git -C "$repo" branch --show-current 2>/dev/null || true)"
	if [[ -z $branch ]]; then
		warn "$name: detached HEAD; skipping guarded upgrade."
		SKIPPED+=("$name")
		continue
	fi

	# 0. Sync with origin/$branch before upgrading so pushes do not fail with
	# non-fast-forward rejections (observed 2026-11-30 and 2026-12-07).
	if git -C "$repo" remote get-url origin >/dev/null 2>&1; then
		if ! git_origin_cmd "$repo" fetch -q origin >>"$LOG_FILE" 2>&1; then
			fail "$name: git fetch origin failed"
			FAILED+=("$name")
			continue
		fi
		if ! git -C "$repo" rev-parse --verify -q "refs/remotes/origin/$branch" >/dev/null 2>&1; then
			warn "$name: branch '$branch' has no remote origin/$branch; skipping guarded upgrade."
			SKIPPED+=("$name")
			continue
		fi
		ahead_cnt="$(git -C "$repo" rev-list --count "origin/$branch..HEAD" 2>/dev/null || echo 0)"
		behind_cnt="$(git -C "$repo" rev-list --count "HEAD..origin/$branch" 2>/dev/null || echo 0)"
		tracked_dirty="$(git -C "$repo" status --porcelain -uno 2>/dev/null || true)"
		if ((ahead_cnt > 0)); then
			if [[ -z $tracked_dirty ]] && is_only_prior_trunk_upgrade_commits "$repo" "origin/$branch..HEAD"; then
				log "$name: resetting stale unpushed trunk-upgrade commit(s) onto origin/$branch before fresh upgrade"
				if ! git -C "$repo" reset --keep "origin/$branch" >>"$LOG_FILE" 2>&1; then
					fail "$name: git reset --keep origin/$branch failed (preserving local/untracked files)"
					FAILED+=("$name")
					continue
				fi
				ahead_cnt=0
				behind_cnt=0
			else
				warn "$name: branch '$branch' has unpushed local commits or tracked edits (ahead=$ahead_cnt, behind=$behind_cnt); skipping to avoid diverging user work."
				SKIPPED+=("$name")
				continue
			fi
		elif ((behind_cnt > 0)); then
			if [[ -n $tracked_dirty ]]; then
				warn "$name: branch '$branch' is behind origin/$branch by $behind_cnt commit(s) with tracked working-tree edits; skipping."
				SKIPPED+=("$name")
				continue
			fi
			if ! git -C "$repo" merge --ff-only "origin/$branch" >>"$LOG_FILE" 2>&1; then
				fail "$name: fast-forward to origin/$branch failed"
				FAILED+=("$name")
				continue
			fi
			log "$name: fast-forwarded '$branch' to origin/$branch (+$behind_cnt)"
		fi
	fi

	# 1. Upgrade everything.
	if ! (cd "$repo" && trunk upgrade -y --no-progress >>"$LOG_FILE" 2>&1); then
		fail "$name: trunk upgrade failed"
		FAILED+=("$name")
		continue
	fi

	# 2. Revert pinact if it moved past the pin.
	# SECURITY/BUGFIX: extract the version ONLY from the enabled entry line
	# (`- pinact@...`), never from comments, which also contain pinact@X
	# strings and would mask a real version bump (head -1 on a full-file
	# grep matched the comment first).
	if grep -qE "^\s*- pinact@" "$repo/.trunk/trunk.yaml"; then
		current="$(grep -E '^\s*- pinact@' "$repo/.trunk/trunk.yaml" | grep -oE '[0-9.]+' | head -1)"
		if [[ $current != "$PINACT_PIN" ]]; then
			log "$name: reverting pinact $current -> $PINACT_PIN"
			sed -i '' "s/^\([[:space:]]*- pinact@\)${current}/\1${PINACT_PIN}/" "$repo/.trunk/trunk.yaml"
		fi
		# 2b. Repair the PINACT-PIN comment: `trunk upgrade` regenerates the
		# whole lint.enabled block and rewrites version strings inside
		# interleaved comments (observed 2026-11-22: "Always revert to
		# pinact@4.1.1" became "pinact@5.0.2"). Normalize any
		# "revert to pinact@X" comment back to the pin.
		if grep -qE "#.*[Rr]evert to pinact@([0-9.]+)" "$repo/.trunk/trunk.yaml"; then
			comment_ver="$(grep -oE '[Rr]evert to pinact@[0-9.]+' "$repo/.trunk/trunk.yaml" | grep -oE '[0-9.]+$' | head -1)"
			if [[ $comment_ver != "$PINACT_PIN" ]]; then
				log "$name: repairing PINACT-PIN comment $comment_ver -> $PINACT_PIN"
				sed -i '' "s/\([Rr]evert to pinact@\)${comment_ver}/\1${PINACT_PIN}/" "$repo/.trunk/trunk.yaml"
			fi
		fi
		# 2c. Hard verification: the enabled entry MUST equal the pin now.
		final="$(grep -E '^\s*- pinact@' "$repo/.trunk/trunk.yaml" | grep -oE '[0-9.]+' | head -1)"
		if [[ $final != "$PINACT_PIN" ]]; then
			fail "$name: pinact still at $final after revert; inspect manually"
			FAILED+=("$name")
			continue
		fi
	fi

	# 3. Validate config still parses.
	if ! (cd "$repo" && trunk upgrade --dry-run --no-progress >>"$LOG_FILE" 2>&1); then
		fail "$name: trunk config validation failed after upgrade; inspect manually"
		FAILED+=("$name")
		continue
	fi

	# 3b. Prune unreferenced tool versions from the shared cache.
	# Upgrades accumulate old versions in ~/.cache/trunk/tools (observed
	# 2026-11-22: 276 stale versions, 4.9 GB). `trunk cache prune` removes
	# only files no repository needs, so pinned versions (e.g. pinact@4.1.1)
	# survive. Run per repo; the cache is shared, so later repos no-op.
	if ! (cd "$repo" && trunk cache prune >>"$LOG_FILE" 2>&1); then
		warn "trunk cache prune failed for $name (non-fatal)"
	fi

	# 4. Commit only trunk.yaml if changed.
	if [[ -n $(git -C "$repo" status --porcelain -- .trunk/trunk.yaml) ]]; then
		git -C "$repo" add .trunk/trunk.yaml
		if [[ ${TRUNK_SKIP_LRC_ATTEST:-0} != "1" ]] && command -v lrc >/dev/null 2>&1; then
			(cd "$repo" && lrc review --staged --skip >>"$LOG_FILE" 2>&1) || true
		fi
		git_commit_cmd=(git -C "$repo")
		if [[ ${TRUNK_FORCE_GPGSIGN:-0} != "1" && ! -t 0 && ! -t 1 ]]; then
			git_commit_cmd+=(-c commit.gpgsign=false)
		fi
		"${git_commit_cmd[@]}" commit -m "chore(trunk): upgrade linters and tools, pin pinact at $PINACT_PIN

trunk upgrade bumps pinact past the documented 4.1.1 pin (v5 rejects
the single-dash -format flag passed by trunk plugins v1.11.0 via
pinact_run.py). Guarded script reverted it; all other linters,
runtimes, plugins, and CLI upgraded to latest." >>"$LOG_FILE" 2>&1 || {
			fail "$name: commit failed"
			FAILED+=("$name")
			continue
		}
		# 5. Push via gh HTTPS credentials (SSH-agent-safe).
		if ! git_origin_cmd "$repo" push origin HEAD >>"$LOG_FILE" 2>&1; then
			fail "$name: push failed (committed locally; push manually)"
			FAILED+=("$name")
			continue
		fi
		log "$name: committed and pushed on $branch"
	else
		log "$name: no changes after upgrade"
	fi

	log "=== $name: done ==="
done

if [[ ${#SKIPPED[@]} -gt 0 ]]; then
	warn "Skipped repos (${#SKIPPED[@]}): ${SKIPPED[*]}"
fi

if [[ ${#FAILED[@]} -gt 0 ]]; then
	fail "Failed repos: ${FAILED[*]}"
	exit 1
fi

log "Completed guarded upgrade across ${#repos[@]} repo(s) (skipped=${#SKIPPED[@]}) with pinact@$PINACT_PIN enforced."
exit 0
