---
name: proactive-repo-sweep
description: Coordinator for scheduled or manual proactive repository sweeps. Enforces [PROACTIVE-SWEEP] isolation, 15-minute time box, PR throttle and file-collision gates, lens rotation, and local digest reporting.
---

# Proactive Repository Sweep Coordinator

Run a bounded, non-colliding proactive pass on one repository (or an explicitly
listed pilot subset) using isolated worktrees and strict approval gates.

## Runtime Budgets and Guardrails

1. **Multi-Signal Session Detection:** Scheduled prompts begin with
   `[PROACTIVE-SWEEP]` at the start of the prompt. The global `PreToolUse` hook
   (`proactive-guard.py`) detects sweep sessions via `workspacePaths` under
   `$HOME/.gemini/antigravity/worktrees`, a 24-hour persisted `conversationId`
   registry
   (`$HOME/.gemini/antigravity/proactive-reports/.sweep-conversations.json`),
   and `lastUserInput.lstrip().startswith("[PROACTIVE-SWEEP]")`. In sweep
   sessions, it enforces primary-checkout read-only protection, blocks unmerged
   writes to public `.jules/sentinel.md`, and blocks all remote pushes and PR
   mutations during the `2B` local-first phase.
2. **Permanent Public Disclosure Boundary (`proactive-sentinel`):** Only `bolt`,
   `palette`, and `code-health` candidates may ever graduate to `2A` Draft PRs.
   `proactive-sentinel` findings and fixes stay permanently off public Draft PRs
   (`SECURITY_REPORT_ONLY` local digest or private GitHub Security Advisories).
3. **Wall-Clock Budget:** Keep the entire sweep under **15 minutes** and inspect
   at most **1 target repository per scheduled pilot run** (or up to 2
   repositories after graduation) to avoid model-quota burn and MCP timeout
   contention.
4. **One Improvement Per Run:** Produce at most **one** verified, cohesive
   improvement (or one high-confidence no-op digest if the codebase is already
   clean). Never bundle unrelated refactors.
5. **Shell Rule:** Execute shell commands through `$HOME/bin/agent-zsh -c '...'`
   on macOS; never evaluate Fish syntax.

## Step-by-Step Sweep Protocol

### Step 0: Active-Sweep Lock & Pre-Flight Self-Healing

Acquire the per-repository active-sweep lease first so the companion Judge slot
never writes a false `Status: MISSED` digest if a sweep runs near the 20-minute
window (always release it after writing the Step 5 digest):

```bash
SWEEP_LOCK_TOKEN="$(uuidgen)"
"$HOME/.gemini/config/proactive/scripts/antigravity-proactive-ctl.sh" sweep-lock acquire \
  --repo "<repo>" --ttl-seconds 1200 --token "$SWEEP_LOCK_TOKEN"
```

(Release before exiting with
`sweep-lock release --repo "<repo>" --token "$SWEEP_LOCK_TOKEN"`.)

Then run pre-flight validation and self-healing before touching any repository
state:

```bash
"$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh" preflight \
  --repo "abhimehro/<repo>" \
  --repo-path "$HOME/dev/<repo>" \
  --auto-heal
```

`preflight --auto-heal` verifies and repairs headless readiness before the sweep
burns time on edits:

1. Prunes stale git worktree entries (`git worktree prune`), fast-forwards clean
   primary checkouts on the default branch (`git merge --ff-only`), and removes
   clean, already-merged `proactive-<repo>-*` worktrees (including squash-merged
   candidates).
2. Refreshes `origin` via headless HTTPS+`gh` fetch fallback (`https-gh` using
   `gh auth git-credential` when `origin` is a GitHub SSH URL, falling back to
   `https-anon` and bounded `ssh -o BatchMode=yes`), avoiding interactive
   1Password Touch ID stalls in unattended cron sessions.
3. Confirms `gh auth status` within a bounded timeout (exits `6` on fetch or
   auth failure).
4. Verifies the target repository's verification toolchain is ready (exits `7`
   with an actionable `remediation=` hint if `uv`, `.venv`, `pytest`, `flake8`,
   `ruff`/`pyflakes`, `Rscript`+`testthat`, or `preflight.sh` is missing).

If `preflight` exits `6` or `7`, stop early and write a short digest noting the
failure and any `remediation=` command. Operators can also repair deployed
skills/hooks/runtime files and run pre-flight checks across repos with:

```bash
"$HOME/.gemini/config/proactive/scripts/antigravity-proactive-ctl.sh" doctor --fix
```

### Step 1: Cleanup Expired Reviewed Worktrees and Check Two-Tier Local + Remote Throttle

1. Prune clean, already-merged or no-op worktrees older than 21 days (longer
   than the 2-week pilot; both dirty worktrees and clean worktrees holding
   unmerged commits ahead of `base_sha` are preserved automatically):
   `$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh cleanup --ttl-days 21`
2. Check the two-tier local `2B` candidate worktree lifecycle throttle plus the
   remote open proactive Draft PR throttle (`>= 2` open bot Draft PRs or any
   `> 7` days old):
   `$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh check-throttle --repo abhimehro/<repo> --include-worktrees --repo-path "$HOME/dev/<repo>" --auto-expire`
   - **`UNJUDGED` tier (`--max-open 2`, strict `> 7d` fail-closed):** `prepare`
     stamps `"lifecycle_state": "UNJUDGED"` into
     `<wt_git_dir>/proactive-meta.json`. Unreviewed candidates remain capped at
     `2` and still fail closed past `7` days even when `--auto-expire` is set.
     Dirty edits or new commits after judgment invalidate `judged_head_sha` and
     automatically downgrade the worktree back to `UNJUDGED`.
   - **`JUDGED`, `REMEDIATING`, & `EXPIRED` tiers (`--max-judged-open 5`, `> 7d`
     auto-expire):** Once the companion `[PROACTIVE-JUDGE-SHADOW]` slot
     evaluates a clean committed candidate (`set-state --state JUDGED` or
     `--state REMEDIATING` with a `0600` `<wt_git_dir>/remediation-packet.json`
     capped at 2 attempts), it leaves the `UNJUDGED` `cap=2` slot and counts
     only against `--max-judged-open` (default `5`), so judged or remediating
     candidates do not starve subsequent weekday sweeps. Under `--auto-expire`,
     `JUDGED` worktrees older than `7` days transition on disk to `EXPIRED`
     (`SLA_7D_AUTO_EXPIRE`, branch and worktree preserved; restorable via
     `proactive-worktree.sh reopen --worktree <dir>` or cleanly archived and
     pruned via `proactive-worktree.sh cleanup --archive-expired`).
   - **`REJECTED` tier:** Deterministic harness/coverage violations and
     `base-check` `CAUSED_BY_CHANGE` regressions are logged to
     `judge-shadow-ledger.jsonl` and retired automatically by the Judge.

   `--include-worktrees` counts candidates registered in git under **any**
   worktree root, not only the default one, so a candidate prepared elsewhere
   cannot slip past the cap. Human worktrees (no `proactive-meta.json`, branch
   not `proactive/*`) are never counted. If exit code `5` is returned, stop
   early and write a short `THROTTLED` note to
   `$HOME/.gemini/antigravity/proactive-reports/YYYY-MM-DD-<repo>.md`. Exit code
   `6` means the `origin` refs could not be refreshed or the worktrees could not
   be enumerated; treat it as `THROTTLED` as well. A verdict rendered from a
   stale `origin/<default_branch>` is how a false "already merged" pass happens,
   so `check-throttle` fails closed rather than guessing.

### Step 2: Load Institutional Context and Select Lens

1. Read `<repo>/AGENTS.md` and check recent git history
   (`git -C "$HOME/dev/<repo>" log --since="7 days ago" --oneline`).
2. Select the lens requested by the prompt, or rotate by weekday if unspecified:
   - **Core / Pipeline Repos (`ctrld-sync`, `email-security-pipeline`,
     `personal-config`, `repoprompt-ce`):** rotate `bolt` -> `code-health` ->
     `palette`, plus a read-only `sentinel` audit.
   - **Scientific / Sensor Repos (`Hydrograph_Versus_Seatek_Sensors_Project`,
     `Seatek_Analysis`, `series_correction_project_updated`):** rotate
     `code-health` -> `bolt` (with mandatory `--numeric-check-cmd` tolerance
     verification at `rtol=1e-10, atol=1e-12` in Python / `tolerance = 1e-10` in
     R) + read-only `sentinel`. **Never** run `palette` on research repos.
3. Read the matching `.jules/<lens>.md` journal in `<repo>` (if present) and the
   corresponding skill (`proactive-sentinel`, `proactive-bolt`,
   `proactive-palette`, or `proactive-code-health`).

### Step 3: Batched File-Path Collision Check (Mandatory BEFORE Profiling or Editing)

Before profiling, benchmarking, or editing any candidate file `<relpath>`,
batch-check every candidate path up front so no wall-clock budget is wasted
profiling a file already owned by an open PR in `abhimehro/<repo>` or an active
local candidate worktree:

```bash
"$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh" check-collisions \
  --repo "abhimehro/<repo>" \
  --file "<relpath1>" --file "<relpath2>" \
  --include-worktrees \
  --repo-path "$HOME/dev/<repo>"
```

`--include-worktrees` is required, not optional. Under `2B` local-first mode
there are no bot PRs at all, so a PR-only check is a **no-op for exactly the
collision class that stranded real work**: two sessions editing the same file in
the same burst. The flag unions in the changed paths of active local candidate
worktrees (`UNJUDGED`, `JUDGED`, and `REMEDIATING`), while skipping clean
`EXPIRED` worktrees so expired zombies cannot permanently lock hot production
files (pass `--include-expired` only if explicitly auditing archived/expired
worktrees). When re-checking collisions from an existing candidate worktree
(such as inside `antigravity-proactive-ctl.sh judge`), pass repeatable
`--exclude-worktree <dir>` so the candidate excludes itself while still
detecting collisions against every sibling candidate worktree. A candidate whose
work already merged is excluded automatically, so it cannot block that path for
the whole 21-day TTL.

Exit codes: `4` = collision — pick a non-overlapping candidate or conclude as a
clean no-op. `5` = `UNVERIFIABLE`, the open-PR listing was truncated, so a
collision could be invisible; treat as a no-op for that path, never as a pass.
`6` = worktrees could not be enumerated or a candidate had no recorded
`base_sha`; the check refuses to under-report, so conclude as a no-op and say
why in the digest.

### Step 4: Isolated Worktree Edit and Hardened Verification

1. Prepare an isolated worktree (refreshes `origin` via headless HTTPS+`gh`
   fetch fallback, resolves default branch via `refs/remotes/origin/HEAD`,
   creates a collision-proof `YYYYMMDDTHHMMSSZ-pid-nonce` worktree, and in
   `local` mode sets worktree-scoped `remote.origin.pushurl = DISABLED` and
   `commit.gpgsign = false` so unattended `2B` local commits never block on
   1Password Touch ID prompts while leaving `~/.gitconfig` and primary checkouts
   untouched):

   ```bash
   WT_PATH="$("$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh" prepare \
     --repo "abhimehro/<repo>" \
     --repo-path "$HOME/dev/<repo>" \
     --lens "<lens>" \
     --mode local)"
   ```

2. Apply the minimal production code fix inside `"$WT_PATH"`. Never edit files
   under `"$HOME/dev/<repo>"` directly, and never edit tamper-evident build,
   dependency, or test-harness paths (`Makefile`, `pyproject.toml`, `uv.lock`,
   `requirements*.txt`, `setup.cfg`, `tox.ini`, `noxfile.py`, `ruff.toml`,
   `.ruff.toml`, `.python-version`, `DESCRIPTION`, `NAMESPACE`, `.Renviron`,
   `scripts/*`, `Scripts/*`, `conftest.py`, `*/conftest.py`, `tests/*`,
   `*/tests/*`, `Tests/*`, `.jules/sentinel.md`).
3. Run hardened verification (strips `SSH_AUTH_SOCK`, `GH_TOKEN`,
   `GITHUB_TOKEN`, and `VIRTUAL_ENV`, and auto-prepends `<wt>/.venv/bin` or
   `<repo_path>/.venv/bin` to `PATH` when the test command does not use
   `uv run`):

   ```bash
   "$HOME/.gemini/config/proactive/scripts/proactive-worktree.sh" verify \
     --worktree "$WT_PATH" \
     --lens "<lens>"
   ```

   (Include `--numeric-check-cmd "<tolerance_assertion>"` whenever `<lens>` is
   `bolt` on a research repository.)

   `verify` runs a **mandatory semantic test-coverage gate** before the suite. A
   hunk that applies cleanly can still delete coverage as collateral, and
   **losing a test does not fail a suite**, so the gate compares the AST of
   every touched Python test file against the pinned `base_sha` and blocks
   (`exit 2`) on any removed test class, any lost test method, and any drop in
   total test count — even when the suite is green. It also blocks touched
   Python files that do not parse, and runs an undefined-name check
   (`ruff --select=F82`, falling back to `pyflakes`) when either is installed.

   Test edits are blocked by default. When a change legitimately requires them,
   pass `--allow-test-edits`; when it _intentionally_ reduces test count, pin
   the new total with `--expected-test-count <n>`. An unpinned drop always
   fails, and a pinned count that does not match also fails.
4. If verification passes, commit the change locally inside `"$WT_PATH"` with a
   conventional prefix (`⚡bolt:`, `🎨palette:`, or `chore(qa):`). Do not commit
   unmerged `sentinel` fixes onto branches destined for public Draft PRs; keep
   `sentinel` reports local (`SECURITY_REPORT_ONLY`) or prepare a private GitHub
   Security Advisory patch.

   If verification fails, the right response depends on **which** gate failed:

   - A gate the sweep itself controls — a tamper-evident build/test path or the
     semantic test-coverage gate — is caused by the change by construction.
     Record the report with `Substatus: HARNESS_OR_COVERAGE_VIOLATION` and leave
     the candidate worktree and branch in place for the companion
     `[PROACTIVE-JUDGE-SHADOW]` slot (`antigravity-proactive-ctl.sh judge`) to
     write the `0600` `JUDGE_REJECT` receipt to `judge-shadow-ledger.jsonl` and
     retire them automatically. If `--numeric-check-cmd` failed (research `bolt`
     tolerance assertion, which the Judge probe stubs to `true`), record
     `Status: CLEAN_NO_OP` (`Substatus: FLOAT_REORDER_DRIFT` when strictly
     verified float-reorder noise per `proactive-bolt`, or
     `Substatus: NUMERIC_EQUIVALENCE_FAILED` otherwise) and force-remove the
     uncommitted worktree only after confirming the digest and worktree
     variables are non-empty:

     ```bash
     [[ -s "$DIGEST_PATH" && -n "$WT_PATH" && -n "$BRANCH_NAME" ]] && \
       git -C "$HOME/dev/<repo>" worktree remove --force "$WT_PATH" && \
       git -C "$HOME/dev/<repo>" branch -D "$BRANCH_NAME"
     ```

   - A failure in the repository's own test or build command is **not**
     automatically the candidate's fault. Jules stranded four good PRs on base
     breakage: deleting a cyclomatic-complexity-1 helper _lowered_ CodeScene
     health and failed the gate, two unrelated shards flaked, and a
     morning-brief change was blocked by a refactoring-agent test failure. Keep
     the worktree in place, record the exact verify command, its exit code, and
     a provisional `Substatus: GATE_FAILURE` in the digest, and stop. The
     companion `[PROACTIVE-JUDGE-SHADOW]` slot (`08:35` pilot or `+20m` under
     `stage-repo --stagger`) runs `antigravity-proactive-ctl.sh judge`, which
     invokes `base-check` automatically on any unclassified `GATE_FAILURE`
     worktree, re-running the failing stage on a pristine `base_sha` worktree
     and appending a `## Base-Check Classification` verdict to the same digest.
     Never run `base-check` inside the sweep: a base re-run can double test time
     and the sweep is boxed at 15 minutes. Never delete a worktree whose failure
     has not been classified — that destroys the evidence the classification
     needs.

### Step 5: Write Local Digest (`2B` Strict Local-First Gate) & Post-Sweep Judge Hand-Off

Write `$HOME/.gemini/antigravity/proactive-reports/YYYY-MM-DD-<repo>.md`
(`chmod 600`) containing:

- **Status:** `CANDIDATE_READY`, `SECURITY_REPORT_ONLY`, `CLEAN_NO_OP`,
  `THROTTLED`, or `MISSED` (written by
  `antigravity-proactive-ctl.sh audit-missed --date YYYY-MM-DD --repo <repo>` if
  a scheduled wake did not run)
- **Substatus:** `NONE` | `FLOAT_REORDER_DRIFT` | `NUMERIC_EQUIVALENCE_FAILED` |
  `HARNESS_OR_COVERAGE_VIOLATION` | `GATE_FAILURE` | `PRE_EXISTING_FAILURE`
  (flag pure reordered `pandas`/`numpy` summation drift
  `1e-10 < max_rel_diff <= 1e-7` under `Status: CLEAN_NO_OP` +
  `Substatus: FLOAT_REORDER_DRIFT`, or non-reorder numeric tolerance failures
  under `Status: CLEAN_NO_OP` + `Substatus: NUMERIC_EQUIVALENCE_FAILED`, when
  discarding the candidate after writing the digest so numeric rejections are
  tracked separately from real `GATE_FAILURE` suite regressions). The sweep only
  ever writes the first five; `PRE_EXISTING_FAILURE` is appended by `base-check`
  during the post-sweep Judge slot in a `## Base-Check Classification` section,
  along with its `Verdict` (`NO_FAILURE` | `FLAKE_ON_RETRY` |
  `PRE_EXISTING_ON_BASE` | `CAUSED_BY_CHANGE`). Only `CAUSED_BY_CHANGE` retires
  the candidate automatically (`JUDGE_REJECT`, removing the worktree/branch
  after writing the shadow-ledger receipt); for `NO_FAILURE`, `FLAKE_ON_RETRY`,
  or `PRE_EXISTING_ON_BASE`, Judge transitions the dirty candidate to `JUDGED`
  (`--allow-dirty-fingerprint` pinned to its evaluated content fingerprint) and
  escalates it (`JUDGE_ESCALATE_HUMAN`) with explicit
  `promote | reject | expire` options so any base breakage can be filed
  separately and operators can clean, commit, and promote it when ready.
- **Repository & Base Commit:** `abhimehro/<repo>` @ `<base_sha>`
- **Lens:** `sentinel` | `bolt` | `palette` | `code-health`
- **Summary & Failure/Perf Mechanism:** 2-4 concise sentences with file/line
  references
- **Verification Receipt:** Exact command run and exit status / timing delta
- **Semantic Gate Receipt:** `tests_before` / `tests_after` plus every `ADDED`
  and `LOST` test name `verify` reported, and the `--expected-test-count` value
  if one was needed
- **Isolated Worktree & Branch:** `<worktree_path>` (`<branch_name>`)
- **Promotion Commands (for human review after pilot graduation):** Exact `git`
  / `gh pr create --draft` commands for `bolt`, `palette`, or `code-health` (or
  private GitHub Security Advisory workflow for `sentinel`), plus guarded
  cleanup commands once the report is written and any failure has been
  classified — normal removal
  (`[[ -s "$DIGEST_PATH" && -n "$WT_PATH" && -n "$BRANCH_NAME" ]] && git -C "$HOME/dev/<repo>" worktree remove "$WT_PATH" && git -C "$HOME/dev/<repo>" branch -D "$BRANCH_NAME"`)
  for clean merged candidates, or forced removal
  (`[[ -s "$DIGEST_PATH" && -n "$WT_PATH" && -n "$BRANCH_NAME" ]] && git -C "$HOME/dev/<repo>" worktree remove --force "$WT_PATH" && git -C "$HOME/dev/<repo>" branch -D "$BRANCH_NAME"`)
  for explicitly classified discards (`CAUSED_BY_CHANGE` / sweep-gate blocks)
  that may retain uncommitted edits. Never remove worktrees with unclassified
  failures.

20 minutes after each sweep slot, the companion `[PROACTIVE-JUDGE-SHADOW]`
sidecar runs
`antigravity-proactive-ctl.sh judge --repo <repo> --date "$SWEEP_DATE" --cron "<sweep_cron>" --local-tier2 --enable-remediation --max-remediation-attempts 2`
to evaluate every `UNJUDGED` candidate worktree across:

- **Tier 1 (Local / Graph):** fast `verify --test-cmd true` policy/coverage
  probe, `base-check` on `GATE_FAILURE`, `git merge-tree --write-tree`,
  `check-collisions --include-worktrees --exclude-worktree <wt>`,
  `ocr delegate preview`, and `gitnexus-review` (`node .gitnexus/run.cjs impact`
  upstream blast-radius + symbol test-reference check).
- **Tier 2 (Reviewer Stack — never run on `sentinel` or
  `SECURITY_REPORT_ONLY`):** Greptile `/cli-review` primary
  (`greptile review --target-branch <base_sha> --json --no-color`, using the
  ChatGPT Pro weekly allotment with Greptile credits backup), local
  `open-code-review` fallback
  (`ocr review --audience agent --format json`, Mistral primary with OpenRouter
  fallback), CodeRabbit/Qodo deferred to native GitHub webhooks post-promotion
  under `--local-tier2` (or local `coderabbit review --agent` without
  `--local-tier2`), and opt-in LiveReview
  (`--with-lrc`, `<= 250` LOC tie-breakers at `< 1` run/day with `>= 2000`
  remaining monthly LOC).
- **Bounded Autonomous Remediation Loop:** For fixable non-sentinel
  `JUDGE_ESCALATE_HUMAN` findings (`REVIEWER_FINDINGS_PRESENT`,
  `CRITICAL_UNTESTED_BLAST_RADIUS`, or `UPSTREAM_MERGE_CONFLICT`), Judge emits
  a `0600` schema-v2 `<wt_git_dir>/remediation-packet.json` containing the
  normalized blocking/non-blocking findings (file, line range, severity, title,
  body), `changed_files`, `verify_cmd`, `tier2.greptile_review_id`, and
  convergence counters (max `2` attempts, strict reduction required). Step
  `(3b)` of the Judge sidecar reads active packets via
  `antigravity-proactive-ctl.sh remediation-packets --repo <repo>` (or the
  `remediation_packet=` paths printed by `judge`), never modifies primary
  checkouts, `.jules/sentinel.md`, or protected build/harness files, escalates
  cleanly on `UPSTREAM_MERGE_CONFLICT`, false positives, or architectural
  decisions (`REMEDIATION_DEFERRED_TO_HUMAN`), applies minimal targeted fixes
  inside the isolated worktree, runs `proactive-worktree.sh verify` before
  committing (reverting and escalating with `REMEDIATION_VERIFY_FAILED` if
  verification fails), commits locally, and re-runs `judge` (since moving
  `HEAD` automatically transitions `REMEDIATING` back to `UNJUDGED`).
- **Ledger & Digest Resolution:** Appends a `0600` receipt to
  `$HOME/.gemini/antigravity/proactive-reports/judge-shadow-ledger.jsonl`,
  appends `## Judge Evaluation` ending with deterministic
  `Action: promote | reject | expire (default: expire on <YYYY-MM-DD>)` (or
  `Action: reject (retired automatically on <YYYY-MM-DD>)` on `JUDGE_REJECT`),
  auto-retires `JUDGE_REJECT` regressions, transitions clean evaluated
  candidates to `JUDGED`, and auto-expires `> 7d` `JUDGED` worktrees to
  `EXPIRED` on disk.

Do **not** push branches or open pull requests during the `2B` local-first
pilot.
