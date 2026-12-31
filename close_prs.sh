#!/usr/bin/env bash
# Close superseded or duplicate pull requests using a safely loaded GH_TOKEN.
#
# SAFETY: Requires --yes for live closes. Optional --dry-run previews targets.
#
# Recovery: closed PRs can usually be reopened with `gh pr reopen <n> --repo <r>`.
set -euo pipefail

DRY_RUN=0
YES=0
SAW_DRY_RUN=0
SAW_YES=0
for arg in "$@"; do
	case "$arg" in
	--dry-run)
		SAW_DRY_RUN=1
		DRY_RUN=1
		;;
	--yes)
		SAW_YES=1
		YES=1
		;;
	-h | --help)
		cat <<'EOF'
Usage: close_prs.sh [--dry-run|--yes]

Closes a hardcoded list of superseded/duplicate PRs from an April 2026 triage.

  --dry-run   Print the close actions; do not call gh.
  --yes       Perform the closes.

Recovery: `gh pr reopen <n> --repo <owner/repo>` for mistakenly closed PRs.
EOF
		exit 0
		;;
	*)
		echo "error: unknown argument: $arg" >&2
		exit 2
		;;
	esac
done

# SECURITY: --dry-run wins over --yes (preview must never become live).
if [[ $SAW_DRY_RUN -eq 1 && $SAW_YES -eq 1 ]]; then
	echo "error: conflicting flags --dry-run and --yes; using preview only (omit --yes for dry-run)" >&2
	DRY_RUN=1
	YES=0
fi

if [[ $DRY_RUN -eq 0 && $YES -ne 1 ]]; then
	echo "This script closes 12 hardcoded PRs from an April 2026 triage run." >&2
	echo "Preview with --dry-run, or re-run with --yes if that is still what you want." >&2
	exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

close_pr() {
	local repo="$1"
	local pr="$2"
	local reason="$3"
	if [[ $DRY_RUN -eq 1 ]]; then
		echo "[DRY RUN] Would close ${repo}#${pr} (${reason})"
		return 0
	fi
	echo "Closing ${repo}#${pr} (${reason})..."
	gh pr close "${pr}" --repo "${repo}" --comment "Automated triage: ${reason}"
}

if [[ $DRY_RUN -eq 1 ]]; then
	echo "[DRY RUN] Previewing close targets (no token load, no gh writes)."
else
	# SECURITY: execute the token helper and capture stdout; do not source it.
	GH_TOKEN="$(bash "${SCRIPT_DIR}/scripts/ensure_gh_token.sh")"
	if [[ -z ${GH_TOKEN} ]]; then
		echo "error: ensure_gh_token.sh returned an empty token" >&2
		exit 1
	fi
	export GH_TOKEN
fi

# SUPERSEDED
close_pr "abhimehro/personal-config" "739" "Superseded / Zero-diff PR"
close_pr "abhimehro/email-security-pipeline" "641" "Superseded / Zero-diff PR"
close_pr "abhimehro/email-security-pipeline" "636" "Superseded / Zero-diff PR"
close_pr "abhimehro/email-security-pipeline" "631" "Superseded / Zero-diff PR"

# EXACT DUPLICATE (from script)
close_pr "abhimehro/ctrld-sync" "701" "Duplicate of a newer automated PR"
close_pr "abhimehro/email-security-pipeline" "634" "Duplicate of a newer automated PR"
close_pr "abhimehro/Seatek_Analysis" "124" "Duplicate of a newer automated PR"

# SEMANTIC DUPLICATE
close_pr "abhimehro/Seatek_Analysis" "126" "Semantic duplicate of a newer automated PR (#127)"
close_pr "abhimehro/personal-config" "735" "Semantic duplicate of a newer automated PR (#741)"
close_pr "abhimehro/email-security-pipeline" "635" "Semantic duplicate of a newer automated PR (#642)"
close_pr "abhimehro/Hydrograph_Versus_Seatek_Sensors_Project" "105" "Semantic duplicate of a newer automated PR (#108)"
close_pr "abhimehro/Hydrograph_Versus_Seatek_Sensors_Project" "101" "Semantic duplicate of a newer automated PR (#108)"
