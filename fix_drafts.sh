#!/usr/bin/env bash
# Mark draft pull requests ready and merge them using a safely loaded GH_TOKEN.
#
# SAFETY: Default is dry-run (preview only). Live merge requires --yes.
#
# Recovery after a live merge:
#   - Reopen is not possible for merged PRs; restore the branch from the merge
#     commit SHA if the branch was deleted (`gh api repos/OWNER/REPO/git/refs`
#     or `git push origin <sha>:refs/heads/<branch>`).
#   - Prefer PR lifecycle scripts (`--apply`) for scale ops; this helper is for
#     explicit one-off REPO/PR pairs only.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
	cat <<'EOF'
Usage: fix_drafts.sh [--dry-run|--yes] REPO PR_NUMBER [REPO PR_NUMBER ...]

Safely loads GH_TOKEN without sourcing external files, then marks each draft
PR ready before merging it with --squash --delete-branch.

Safety gates:
  --dry-run   (default) Print the ready+merge actions; do not call gh writes.
  --yes       Perform the ready+merge actions for the listed pairs.

Recovery: merged PRs cannot be reopened; recreate the head branch from the
merge commit SHA if --delete-branch removed it.
EOF
}

DRY_RUN=1
SAW_DRY_RUN=0
SAW_YES=0
ARGS=()
for arg in "$@"; do
	case "$arg" in
	-h | --help)
		usage
		exit 0
		;;
	--dry-run)
		# SECURITY: preview is sticky — later --yes must not clear it.
		SAW_DRY_RUN=1
		DRY_RUN=1
		;;
	--yes)
		SAW_YES=1
		# SECURITY: only enable live when --dry-run was never requested.
		if [[ $SAW_DRY_RUN -eq 0 ]]; then
			DRY_RUN=0
		fi
		;;
	*)
		ARGS+=("$arg")
		;;
	esac
done

# SECURITY: conflicting gates — prefer preview (fail-secure) and refuse ambiguity.
if [[ $SAW_DRY_RUN -eq 1 && $SAW_YES -eq 1 ]]; then
	echo "error: conflicting flags --dry-run and --yes; preview wins — omit --yes for dry-run, or pass --yes alone to apply" >&2
	DRY_RUN=1
fi

if [[ ${#ARGS[@]} -lt 2 || $((${#ARGS[@]} % 2)) -ne 0 ]]; then
	echo "error: expected REPO PR_NUMBER pairs" >&2
	usage >&2
	exit 2
fi

# Validate pairs before any network / token work.
for ((i = 0; i < ${#ARGS[@]}; i += 2)); do
	repo="${ARGS[i]}"
	pr="${ARGS[i + 1]}"
	if ! [[ ${pr} =~ ^[0-9]+$ ]]; then
		echo "error: invalid PR number for ${repo}: ${pr}" >&2
		exit 2
	fi
done

if [[ $DRY_RUN -eq 1 ]]; then
	# SECURITY: preview is self-contained — do not require gh.
	echo "[DRY RUN] Would mark ready and merge the following PRs:"
	for ((i = 0; i < ${#ARGS[@]}; i += 2)); do
		echo "  gh pr ready ${ARGS[i + 1]} --repo ${ARGS[i]}"
		echo "  gh pr merge ${ARGS[i + 1]} --repo ${ARGS[i]} --squash --delete-branch"
	done
	echo "Re-run with --yes to apply."
	exit 0
fi

if ! command -v gh >/dev/null 2>&1; then
	echo "error: gh CLI is required for live --yes execution but not installed" >&2
	exit 1
fi

# SECURITY: execute the token helper and capture stdout; do not source it.
GH_TOKEN="$(bash "${SCRIPT_DIR}/scripts/ensure_gh_token.sh")"
if [[ -z ${GH_TOKEN} ]]; then
	echo "error: ensure_gh_token.sh returned an empty token" >&2
	exit 1
fi
export GH_TOKEN

fix_and_merge() {
	local repo="$1"
	local pr="$2"
	echo "Marking ${repo}#${pr} ready and merging..."
	gh pr ready "${pr}" --repo "${repo}"
	gh pr merge "${pr}" --repo "${repo}" --squash --delete-branch
}

for ((i = 0; i < ${#ARGS[@]}; i += 2)); do
	fix_and_merge "${ARGS[i]}" "${ARGS[i + 1]}"
done
