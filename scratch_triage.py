import datetime
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

from gh_token_env import load_gh_token_env
from pr_reference import parse_pr_reference, parse_repo_name

repos = [
    "abhimehro/personal-config",
    "abhimehro/ctrld-sync",
    "abhimehro/email-security-pipeline",
    "abhimehro/Seatek_Analysis",
    "abhimehro/Hydrograph_Versus_Seatek_Sensors_Project",
    "abhimehro/series_correction_project_updated",
]


def run_cmd(cmd):
    env = load_gh_token_env()
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120)
        return res.returncode == 0, res.stdout, res.stderr
    except subprocess.TimeoutExpired:
        return False, "", "Timeout expired"


def _contains_all_keywords(title_lower, lower_kws):
    for kw in lower_kws:
        if kw not in title_lower:
            return False
    return True


def _find_matching_prs(all_prs, repo, title_keywords):
    lower_kws = tuple(kw.lower() for kw in title_keywords)
    matches = []
    for p in all_prs:
        if p["repo"] != repo:
            continue
        title_lower = p.get("title_lower")
        if title_lower is None:
            p["title_lower"] = title_lower = p["title"].lower()

        if _contains_all_keywords(title_lower, lower_kws):
            matches.append(p)
    return matches


def _process_pr_group(matches, repo, rationale, groups):
    if len(matches) > 1:
        matches = sorted(matches, key=lambda x: x["number"], reverse=True)
        keep = matches[0]
        dups = matches[1:]
        groups.append(
            {"repo": repo, "keep": keep, "dups": dups, "rationale": rationale}
        )
        for d in dups:
            d["status_action"] = "CLOSE"
        keep["status_action"] = "KEEP"


GROUPING_RULES = [
    # personal-config
    (
        "personal-config",
        ["eval", "cwe-78"],
        "Same CWE-78 eval injection theme; keep newest",
    ),
    ("personal-config", ["qa & agentic review"], "Duplicate QA reviews; keep newest"),
    (
        "personal-config",
        ["markdown table"],
        "Bolt perf optimizations for markdown tables; keep newest",
    ),
    ("personal-config", ["palette", "prompt"], "Palette UX prompts; keep newest"),
    # email-security-pipeline
    ("email-security-pipeline", ["empty state"], "Palette empty states; keep newest"),
    (
        "email-security-pipeline",
        ["video frame"],
        "Bolt video frame performance; keep newest",
    ),
    # series_correction
    (
        "series_correction_project_updated",
        ["itertuples"],
        "Bolt dataframe iteration perf; keep newest",
    ),
    (
        "series_correction_project_updated",
        ["iteration", "performance"],
        "Iteration optimizations; handled by above/keep newest",
    ),
]


def group_prs(all_prs, triage_md):
    # manual grouping logic based on patterns
    groups = []

    for repo, title_keywords, rationale in GROUPING_RULES:
        matches = _find_matching_prs(all_prs, repo, title_keywords)
        _process_pr_group(matches, repo, rationale, groups)

    for g in groups:
        dups_str = ", ".join([f"**#{d['number']}**" for d in g["dups"]])
        triage_md.append(
            f"| {g['repo']} **#{g['keep']['number']}** | {dups_str} | {g['rationale']} |"
        )


def _fetch_repo_prs(repo):
    # SECURITY: Validate repository name to prevent option injection (CWE-88)
    repo = parse_repo_name(repo, loc=("scratch_triage.py", None), strict=False)
    if not repo:
        return []
    repo_prs = []
    success, stdout, _ = run_cmd(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,title,author,headRefName,mergeStateStatus,state,createdAt",
        ]
    )
    if success:
        prs = json.loads(stdout)
        for pr in prs:
            # ⚡ Bolt Optimization: Use rpartition() over split() to avoid intermediate list allocation overhead
            pr["repo"] = repo.rpartition("/")[2]
            pr["full_repo"] = repo
            # ⚡ Bolt Optimization: Hoist title lowering out of filtering loops to prevent redundant C-level string allocations
            pr["title_lower"] = pr["title"].lower()
            repo_prs.append(pr)
    return repo_prs


# ASSUMES: callers already ran parse_pr_reference (CWE-88 gate) before mutating.
_PR_MUTATIONS = {
    "close": (
        "Closing {repo}#{num} (duplicate)",
        ("--comment", "Closing as superseded/duplicate of newer PR."),
        "closed",
    ),
    "merge": (
        "Merging {repo}#{num}",
        ("--squash", "--admin"),
        "merged",
    ),
}


def _run_pr_mutation(repo: str, num: int, kind: str) -> str:
    """Run a validated ``gh pr`` close/merge; never claim success on failure."""
    label_fmt, extra, ok = _PR_MUTATIONS[kind]
    print(label_fmt.format(repo=repo, num=num))
    success, _, err = run_cmd(["gh", "pr", kind, str(num), "--repo", repo, *extra])
    if success:
        return ok
    print(f"Failed to {kind}: {err}")
    return "escalated"


def _close_pr_action(repo: str, num: int) -> str:
    return _run_pr_mutation(repo, num, "close")


def _merge_pr_action(repo: str, num: int) -> str:
    return _run_pr_mutation(repo, num, "merge")


def _process_pr(pr):
    # SECURITY: Validate repo and PR reference before executing gh commands (CWE-88).
    # Fail closed on None/non-str full_repo (dict.get default only covers missing keys).
    raw_repo = pr.get("full_repo")
    raw_number = pr.get("number")
    ref = parse_pr_reference(
        raw_repo if isinstance(raw_repo, str) else "",
        "" if raw_number is None else str(raw_number),
        loc=("scratch_triage.py", None),
        strict=False,
    )
    if not ref:
        return pr, "escalated"

    action_by_status = {
        "CLOSE": "close",
    }
    kind = action_by_status.get(pr.get("status_action"))
    if kind is None and pr.get("mergeStateStatus") in ("CLEAN", "HAS_HOOKS"):
        kind = "merge"
    if kind is not None:
        return pr, _run_pr_mutation(ref.repo, ref.number, kind)

    print(f"Holding {ref.repo}#{ref.number} ({pr.get('mergeStateStatus')})")
    return pr, "escalated"


def _bucket_pr_actions(all_prs):
    """Run validated mutations and partition results by action outcome."""
    buckets = {"closed": [], "merged": [], "escalated": []}
    # ⚡ Bolt Optimization: Dynamic thread concurrency to eliminate batching latency
    with ThreadPoolExecutor(max_workers=min(len(all_prs) or 1, 32)) as executor:
        for pr, action in executor.map(
            _process_pr, sorted(all_prs, key=lambda x: (x["repo"], -x["number"]))
        ):
            buckets.get(action, buckets["escalated"]).append(pr)
    return buckets


def _write_triage_md(run):
    """Write tasks/pr-triage.md from run context (today_iso, buckets, group_rows)."""
    today_iso = run["today_iso"]
    buckets = run["buckets"]
    merged = buckets["merged"]
    closed = buckets["closed"]
    escalated = buckets["escalated"]
    triage_md = [
        f"# PR triage — backlog cleanup test ({today_iso})\n",
        "**Policy:** squash merge, stale_days 30, auto-fix enabled, mode review-and-merge. **No force-push.**\n",
        "## Duplicate / supersede groups\n",
        "| Keep (canonical) | Close as duplicate / superseded | Rationale |",
        "| --- | --- | --- |",
    ]
    # ASSUMES: caller already ran group_prs (sets CLOSE/KEEP) and passed its markdown rows.
    triage_md.extend(run.get("group_rows") or [])
    triage_md.extend(
        [
            "\n## Escalate / defer (no autonomous merge)\n",
            "| PR | Reason |",
            "| --- | --- |",
        ]
    )
    for p in escalated:
        triage_md.append(
            f"| {p.get('repo', p.get('full_repo', '?'))} **#{p.get('number', '?')}** | {p.get('mergeStateStatus', 'unknown')} status - requires human review or CI fix |"
        )
    triage_md.extend(
        [
            "\n## Outcomes\n",
            f"- **Executed:** {len(closed)} duplicate closures, {len(merged)} squash merges.",
            f"- **Deferred:** {len(escalated)} held.",
        ]
    )
    with open("tasks/pr-triage.md", "w") as f:
        f.write("\n".join(triage_md) + "\n")


def _append_pr_links(report_md, heading, prs, line_fmt):
    report_md.append(heading)
    for p in prs:
        report_md.append(line_fmt(p))


def _write_session_md(run):
    """Append session metrics to tasks/review-session-reports.md."""
    today_iso = run["today_iso"]
    all_prs = run["all_prs"]
    buckets = run["buckets"]
    merged = buckets["merged"]
    closed = buckets["closed"]
    escalated = buckets["escalated"]
    report_md = [
        f"\n## Run — {today_iso} (backlog cleanup E2E, review-and-merge)\n",
        "### Repos processed\n",
    ]
    for i, r in enumerate(repos, 1):
        report_md.append(f"{i}. `{r}`")
    report_md.extend(
        [
            "\n### Metrics\n",
            "| Metric | Count |",
            "| --- | ---: |",
            f"| PRs inventoried (open) | {len(all_prs)} |",
            f"| PRs merged (squash) | {len(merged)} |",
            f"| PRs closed (duplicate) | {len(closed)} |",
            f"| PRs escalated / held | {len(escalated)} |\n",
            "### Merged (squash)\n",
        ]
    )
    current_repo = None
    for p in merged:
        if p["repo"] != current_repo:
            report_md.append(f"\n**{p['repo']}**\n")
            current_repo = p["repo"]
        report_md.append(f"- https://github.com/{p['full_repo']}/pull/{p['number']}")
    _append_pr_links(
        report_md,
        "\n### Closed (duplicate / superseded / zero-diff)\n",
        closed,
        lambda p: f"- https://github.com/{p['full_repo']}/pull/{p['number']}",
    )
    _append_pr_links(
        report_md,
        "\n### Held open / escalated\n",
        escalated,
        lambda p: (
            f"- https://github.com/{p.get('full_repo') or p.get('repo') or 'unknown/unknown'}"
            f"/pull/{p.get('number', '?')} — {p.get('mergeStateStatus', 'unknown')}"
        ),
    )
    with open("tasks/review-session-reports.md", "a") as f:
        f.write("\n".join(report_md) + "\n")


def _write_reports(run):
    """Persist triage + session markdown from a single run context dict."""
    _write_triage_md(run)
    _write_session_md(run)


def main() -> None:
    # NOTE: body lives in main() so CodeScene Global Conditionals stay below threshold.
    all_prs = []
    # ⚡ Bolt Optimization: Parallelize N+1 read-only API calls using map() to significantly speed up PR fetching
    # ⚡ Bolt Optimization: Dynamic thread concurrency to eliminate batching latency
    with ThreadPoolExecutor(max_workers=min(len(repos) or 1, 32)) as executor:
        for repo_prs in executor.map(_fetch_repo_prs, repos):
            all_prs.extend(repo_prs)

    # ⚡ Bolt Optimization: Hoisted datetime.date.today().isoformat() out of formatting blocks to avoid redundant parsing overhead
    today_iso = datetime.date.today().isoformat()
    # ASSUMES: group_prs stamps status_action before mutations read it.
    group_rows = []
    group_prs(all_prs, group_rows)
    buckets = _bucket_pr_actions(all_prs)
    _write_reports(
        {
            "today_iso": today_iso,
            "all_prs": all_prs,
            "buckets": buckets,
            "group_rows": group_rows,
        }
    )
    print(
        f"Done. Merged: {len(buckets['merged'])}, Closed: {len(buckets['closed'])}, "
        f"Escalated: {len(buckets['escalated'])}"
    )


if __name__ == "__main__":
    main()
