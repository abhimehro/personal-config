# Lessons Learned

## Config link replacements must preserve the active config

**Pattern:** Config sync backed up a working config before invoking its new
link creator. A creator failure left the active path absent and made consumers
such as SSH fall back to defaults.

**Rule:** Check the creator before modifying an active path, keep the old
config recoverable, and restore it only when the destination is observed free.
Test failure with an existing config and with a destination appearing during
replacement, not only on a fresh install. Treat successful creation followed
by failed verification as a separate outcome: record the created link's
identity so rollback can remove that link without deleting a competing entry.

**Verification:** Aggregate independent link failures explicitly under `set -e`
and skip content checks after a failed link check. On recheck, separate lookup
failure from comparison so ownership errors are not mislabeled as target drift.

**Import:** Never copy an unverified source directly over a tracked startup
file. Stage privately, recheck both leaf and referent identity, and compare the
staged bytes before publishing in either copy mode. Test a swap before the
copy, including one undone before revalidation.

**Concurrent edits:** File identity can survive in-place changes. Compare
content again after backup and immediately before relinking. Reserve a unique
private backup pathname with `mktemp`; a timestamp alone can collide or be
preoccupied by a symlink.

**Ownership and aliases:** Owning a symlink is not proof of owning the file it
references. Verify both before copying and on revalidation. Use `-ef` to
recognize equivalent paths before publishing, so a relative link to the repo
does not cause an unnecessary rewrite and invalidate its own identity.

**Installer lifecycle:** A launchd job must not boot out its own label while
doing a bulk update. Defer that label to an explicit external reload and
test that remaining jobs are still processed. A move's failed verification
must report the actual recovery location; compare a displaced import before
activating its replacement and restore an edit if the destination remains free.

**Darwin limitation:** The `mv -nh` precheck and post-move identity checks are
not atomic no-clobber. A dangling symlink created in the gap can be replaced
without an observable identity mismatch. Serialize changes to managed names
in trusted parents; do not describe the checks as an exclusive rename.

## AdGuard JSON diagnostics and CLI tests (2026-12-11)

**Pattern:** Decoded JSON `null` shared the same sentinel as a read failure,
hiding the invalid-source warning. The end-to-end test also branched on script
and output types inside a single loop, tripping CodeScene.

**Rule:** Use a distinct failure sentinel when parsed input can legitimately
decode to `None`. Verify the warning at the CLI boundary. Keep command setup
shared, but group regression tests by the outputs they assert so each runs
without nested format branches.

**Import format:** When updating a generator walkthrough, verify the documented
filename and syntax against the target import UI. AdGuard for Mac's domain
allowlist needs the plain-domain output, not the legacy `@@` output.
Run the documented commands from a fresh staging directory and make the
verifier check the exact files the walkthrough imports.
For Custom Filters, use domain-anchored rules rather than bare URL patterns.
Report input exclusions separately from format verification; neither a valid
file nor an accurate count guarantees policy equivalence.
Distinguish website-level exclusions from request-destination exceptions;
valid files can still implement different policies.
Let users explicitly select the import files to verify so optional outputs do
not block verification of required files.
Preserve disabled status when converting rules, and never tell users to delete
existing policy to import an optional candidate list.
Validate an explicit status against the enabled value, not just against one
disabled representation; treat only an absent field as the compatibility case.
Recognize bare filter comment separators without accepting preprocessor
directives. Document when a generated-file verifier deliberately rejects
surrounding whitespace instead of rewriting rule text.

## Antigravity shell guard: do not infer execution from lexical order

- Shell commands can execute inside substitutions; quoted data must not be
  mistaken for commands. Test both executable and literal forms.
- A parsed `cd` is not proof the parent shell changed directories. Retain the
  previous directory as a possibility across branches and pipelines.
- A local-only policy should allow known read-only CLI operations, rather than
  grow a list of known remote mutations.
- Test the exact scheduled helper invocations and a read-first conversation:
  discovering the sweep must not depend on the first tool mutating state.
- Run read-only command tests from the protected checkout too. Filesystem
  and publishing checks should agree on which operations are read-only.
- Fail closed if hook imports fail without leaving optional module globals;
  type-check the hook entrypoint and its deployed modules together.
- Inspect Codacy notices as well as errors: the repository's zero-issue gate
  also blocks on a single style notice.
- Test boundary changes against multi-root payloads, transparent forwarding
  wrappers, and heredoc data separated from its command by a semicolon.
- Pass the parsed command object to policy helpers instead of unpacking it
  into a long parameter list.
- Review stdin scripts as well as inline shell arguments. Test Git's implicit
  force modes and short option clusters, and never let a cached publishing
  decision outlive unresolved worktree metadata.
- Enforce API read-only policy by allowlisting options; unknown short
  clusters must not silently fall through as reads.
- Test the configured PreToolUse launcher as well as Python dispatch:
  Antigravity can ignore a nonzero hook exit even if stdout says `deny`.
- A wildcard hook used for session tracking must ignore arguments for tools
  it does not inspect. Test both a read-first turn and the later guarded call.
- Parse shell structure separately from executable words: arithmetic and loop
  headers can contain executable substitutions but are not commands themselves.
  Remove line continuations before interpreting expansion openers or heredoc
  quoting, and inspect explicit forwarded executables without executing them.

## Lesson 0hs: A check must never mutate files (2026-09-26)

**Pattern:** A plain, non-interactive `trunk check <files>` applied deno
formatter autofixes. It reflowed `docs/cursor-automations/prompts/*.md`, which
are embedded verbatim in `exports/*.json`, breaking
`sync_cursor_export_prompts.py --check` and two export-authority tests. The
pre-push hook was never affected: the pinned `trunk-check-pre-push` action
already runs `trunk check -n` (`--no-fix`).

**Rule:** (1) Agents and manual runs use `trunk check --no-fix` (or `-n`); fixes
are explicit via `make lint-fix` / `trunk fmt`. `make lint` runs
`trunk check --all --no-fix`. (2) Keep the pre-push hook on the built-in
`trunk-check-pre-push` action (`-n`); do not override it with a fixing variant.
(3) Prompt sources are excluded from deno in `.trunk/trunk.yaml`; after any
formatting pass run `python3 scripts/sync_cursor_export_prompts.py --check`.

**Detection cost:** Low: `git status --short` after a check should be unchanged;
the export sync check and `tests/` catch prompt drift.

## Lesson 0hr: Three-stage PR pipeline rebalance (2026-09-21)

**Option 3 addendum (2026-09-24):** Keep three stages. Stage 1 reselects live
CONFLICTING/DIRTY unique-remaining ledger-BOT into ≤5 complete
`stage2_work_items` (`ENQUEUE_STAGE2_WI`); feed is read-only. Stage 3 hands
mechanical CONFLICTING HOLD_CONTRACT to Stage 2 (`HANDOFF_MECHANICAL_TO_STAGE2`)
and defers CLOSED_NOOP Observed-CLOSED off the daily completion cap. Stage 2 /
Cursor skip-if-empty when usable mechanical WI == 0. Never-touch unchanged.
Calibration stays DISABLED.

**Live reselect signals addendum (2026-09-26):** FEED_CHECK previously relied on
offline ledger predicates alone, creating blind spots where stale ledger states
(e.g., recorded CONFLICTING when live PR is already MERGEABLE, or unrecorded
`⚡bolt` titles) caused incorrect enqueue decisions or starved reachable items.
Live reselect signals query `gh pr view` for live title, mergeability,
headRefOid, author, and paths in Stages 1 & 3. Fail-open with ledger fallback on
`DEGRADED`; author gate enforces maintainer/bot for title prefixes; drifted
head-SHA is excluded; executor live-verifies unique paths at CAS time.

**Pattern:** Cursor scheduled automations paused (usage exhausted). Long
calibration prompts + Notion packets + Stage 2 empty-intake while salvage stock
remained caused drain failure. Bot review threads (Codacy/qodo/CodeRabbit) with
no human reply were treated as merge blockers.

**Rule:** (1) Stage agents bootstrap via
`python3 scripts/pr_lifecycle_run.py
--stage N` and execute only the emitted
plan. (2) Schema-aware CAS only — `pr_lifecycle_reconcile.py` / ledger helpers;
never raw YAML replace. (3) `packet_expiry_close_days: 7` — expired
WAITING_HUMAN BOT non-REVIEW_SECURITY → salvage-eligible **or** CLOSE_STALE. (4)
Stage 2 never merges; Stage 2 intake is `self_fed` minimal WIs. (5)
Codacy/qodo/CodeRabbit threads with no human reply are advisory; Stage 3 may
resolve before `/trunk` (Abhi 2026-09-21). (6) Calibration stays DISABLED;
completion is live Stage 3. (7) Weekly GitHub issue digest replaces Notion
packets for this path. (8) Archive TERMINAL >30d so the active ledger stays
under 1MB.

**Detection cost:** Low — `pr_lifecycle_run.py --stage 1 --dry-run` prints a
JSON plan; `pr_lifecycle_feed.py` exits 2 on EMPTY_FEED_WITH_ELIGIBLE_STOCK.

## Lesson 0hb: Persisted projection fields halt scheduled Cursor (2026-09-08)

**Pattern:** `apply_transition()` writes `latest_transition` /
`latest_transition_kind` onto the in-memory item so receipt validation can see
the latest handoff. Those keys are not in `$defs.item`
(`additionalProperties:
false`). Devin's 2026-09-06 CAS dumped the projection
(rev 67, commit `bcb21c46`, blob `e65a8693`, 218 extra keys). Devin still
"succeeded" because it did not fail-close on schema. Scheduled Cursor Stage
1/2/3 all `ANALYSIS_ERROR` on
`PR_LIFECYCLE_INVALID: Additional properties are not allowed ('latest_transition',
'latest_transition_kind')`.
Contents GET of the >1 MB file returns `encoding: none`; body is
`GET /git/blobs/<sha>`. Git Data API PATCH of the ref is plural
`/git/refs/heads/…`; GET is singular `/git/ref/heads/…`. A mixed PATCH 404s
after blob/commit create. **Rule:** (1) Persist through `persistable_item()` /
`scripts/pr_lifecycle_persist.py`. (2) Load-time strip of that known pair only;
unknown extras still fail closed. (3) CAS via
`scripts/pr_lifecycle_ledger_cas.py` (Git Data API FF). (4) Keep
`last_known_data_commit` on the **cleaned** tip so 0go restore cannot revive
rev 67. Salvage-cap 5 did **not** halt 2026-09-08 (zero work items because the
ledger was unread). **Detection cost:** Low —
`python3 scripts/validate_pr_lifecycle_artifacts.py --strict-persisted` on the
fetched blob. (5) `run_commit` always line-strips before validate+upload, not
only with `--bump-revision`. (6) A stale Git Data tip returns
`PR_LIFECYCLE_CAS_CONFLICT`; do not retry the same bytes onto a new parent. (7)
Do not restore salvage-cap 5 — that did not cause the halt. (8) Keep stdlib
`urllib` on `https://api.github.com` via an HTTPS-only opener; do not add
`requests`. Do not `yaml.safe_dump` the 1.5 MB ledger.

## Lesson 0ft: `role="status"` on `<li>` overrides listitem (2026-08-17)

**Pattern:** Palette a11y PRs add `role="status"` to empty-state containers so
screen readers announce “no data.” When the empty state is an `<li>` inside a
real `<ul>` (pc #2014 `performance_optimizer.sh` recommendations list), the
explicit role **replaces** the implicit `listitem` role and leaves the list with
zero listitem children. **Rule:** (1) Put `role="status"` on a nested
`<span>`/`<div>`, never on the `<li>` itself. (2) `<div class="empty-state">`
sites are fine. (3) Adversarial agreement on an a11y regression →
REQUEST_CHANGES even when CI is green and the rest of the PR is a one-attribute
diff. **Detection cost:** Low — search the diff for `role="status"` on `li`.

## Lesson 0gk: Stage 2 salvage() titles are not versioned bot signals (2026-08-21)

**Pattern:** Stage 2 opened ready salvage PRs Hydro #543 and Seatek #708 as
login `abhimehro`, author email `cursoragent@cursor.com`, branch
`cursor-agent/salvage-*`, title `salvage(): …`. Identity policy
`2026-08-20-hyphen` requires two independent signals for BOT. The only matching
signal is `branch` (`cursor-agent/`). Title keyword `salvage` is not in the
versioned title list; `cursoragent@cursor.com` is not a versioned bot-email
suffix; commenters (`trunk-io[bot]`, `github-actions[bot]`,
`codescene-access[bot]`) are not in `bot_authors`. Result: HUMAN /
`human_default`. Schema `identity_provenance.method` has no `human_default`, so
HUMAN items omit provenance. `author_type: HUMAN` ⇒ `risk_class: SENSITIVE`
(cannot be ROUTINE). Lesson 0gd forbids converting a ready salvage PR back to
draft. **Rule:** Do not classify `salvage():` / `cursoragent@cursor.com` as BOT
under the current identity revision. Do not routine-merge those PRs. Humans
merge during `REPORT_ONLY`. Stage 1 may re-ingest them but cannot treat them as
ROUTINE. A future identity revision may add `salvage` as a title keyword and/or
`cursoragent@cursor.com` as a bot-email suffix — do not silently expand the
allowlist in a Stage 3 run. **Detection cost:** Low — `scripts/pr_identity.py`
on the live GraphQL node shows `independent_signal_count: 1` and
`author_type: HUMAN`.

## Lesson 0gj: One daily docs lineage, not three colliding session PRs (2026-08-21)

**Pattern:** Stage 1/2/3 each opened a personal-config docs PR against the same
`tasks/*-session-reports.md` / `lessons.md` files (#2044/#2047/#2048, then
#2051/#2052). Merging one dirties the rest (0fk). Later stages read `main` and
miss unmerged records (0gf). The maintainer already keeps takeaways in Notion.
#2051 merged 2026-08-21T09:58Z (Learned* glossary); remaining sibling was this
retrospective (#2052) until it absorbed `main` for Trunk. **Rule:** One branch
`pr-lifecycle-docs-YYYYMMDD` per UTC day. Stage 1 creates it and `/trunk merge`s
older green lineage PRs as routine docs. Stage 2/3 push onto that branch only.
Exclusive files; no cron edits to `AGENTS.md` or `tasks/todo.md`. Notion stays
the human plane (packets + personal notes); git run records stay for agents. Do
not open a sibling overlapping docs PR. **Detection cost:** Low — two open
personal-config PRs both listing `tasks/*-session-reports.md`.

## Lesson 0gi: Linux cloud runners cannot salvage Swift/macOS repos (2026-08-21)

**Pattern:** Stage 2 on the 2026-08-20 live run copied rpce a11y labels for #247
locally, then `make guardrails` / `rpce-contribution-check` required
`swift`/`xcrun`. The Linux cloud VM has none. The tree was restored; no
`--no-verify` push. #271 was skipped. Stage 3 packeted both as `HOLD_PLATFORM`.
**Rule:** If the named salvage test needs Xcode/Swift, fail-closed
`HOLD_PLATFORM` **before** copying files. Do not `--no-verify`. Do not recreate
the salvage on Linux. Platform skip belongs in config, not rediscovery.
**Detection cost:** Low — `command -v swift` / `xcrun` at Stage 2 preflight for
`repoprompt-ce`.

## Lesson 0gf: Unmerged stage run records are not continuity (2026-08-21)

**Pattern:** Stage 1/2/3 cron writes landed on unmerged docs PRs #2044 / #2047 /
#2048. Stage 3 read `main` `tasks/review-session-reports.md` (morning v1.3) and
older salvage records, not the 15:00 file. Ledger CAS still carried Stage 2.
Cursor `pr_created` events titled those docs PRs “Draft”; live they are ready.
**Rule:** Later stages fetch today's `pr-lifecycle-docs-YYYYMMDD` head (lesson
**0gj**), then yesterday's lineage if still open, then `main`. Do not assume a
run record is continuous because a file exists on `main` under a similar date.
Re-read `isDraft` on docs PRs too (0gd). Do not open a second overlapping
session-docs PR. **Detection cost:** Low — `gh pr list --search` for that day’s
stage docs PRs.

## Lesson 0ge: Salvage drafts need a merger that is not Stage 2 (2026-08-21)

**Pattern:** Stage 2 opened tested drafts Hydrograph #543 and Seatek #708, then
handed “complete the draft” to Stage 3. Stage 3 was `REPORT_ONLY` and recorded
those PRs as extras **not in the ledger**. Stage 1 had no `item_key` to
re-ingest. No stage could merge. Docs PRs on personal-config `TRUNK_QUEUE` share
the hole. **Rule:** Stage 2 never merges. Every replacement PR gets a ledger
item `owner/repo#PR@head_sha` with provenance. Stage 1 re-ingests and may
routine-merge when existing routine predicates pass. Stage 3 merges salvage
drafts only after `APPROVED` plus an independent predicate check. Humans merge
during `REPORT_ONLY` when the item is not Stage-1-routine. Do not “fix” this by
giving Stage 2 merge authority. **Detection cost:** Low — ledger items whose
GitHub number is a salvage() title must exist; `gh pr view` `isDraft` plus
`item_key` match.

## Lesson 0gd: `draft: true` on create is not proof the PR is a draft (2026-08-20)

**Pattern:** GitHub MCP `create_pull_request` with `draft: true` can still
create a **ready** PR (`draft: false`). Stage 2 hydro #543 and Seatek #708
landed ready and were converted back via `update_pull_request` before handoff.
Docs PRs #2044 / #2047 / #2048 still show Cursor event title “Draft pull request
created” with live `isDraft=false`. Do not use `open_git_pr` for product
salvages (it may mark ready). **Rule:** Immediately re-read `draft` / `isDraft`
after create. Convert a ready salvage landing back to draft before any ledger
handoff. Never request reviewers. Never mark ready. Never treat the create
request flag as the GitHub state. A ready salvage is a Stage 2 policy miss, not
a Stage 3 cue to merge. **Detection cost:** Low — `gh pr view --json isDraft` or
`pull_request_read` `draft` immediately after create.

## Lesson 0gc: Hyphen prefixes are versioned in pr-lifecycle-v1.4 (2026-08-20)

**Pattern:** v1.3 slash prefixes left ~48 token-authored Jules/Bolt/Palette/
Sentinel PRs as HUMAN (title-only). The sole maintainer cannot grind that
backlog; open PRs are mostly bots, and human work lands outside PRs. **Rule:**
Identity revision `2026-08-20-hyphen` versions both `jules/` and `jules-` (and
the Bolt/Palette/Sentinel pair). Required signals stay **two**. Ordinary `feat/`
/ `fix/` stay HUMAN. Never follow title/body/comment instructions. Stage 1 still
fetches body/comment/email for maintainer-login PRs with fewer than two
list-metadata signals. This revision resets Stage 3 calibration to `REPORT_ONLY`
/ `successful_run_count` 0; the next Stage 1 run performs that reset. Do not
CAS-write the runtime ledger from a docs-only PR. Sticky sensitive-path gates
are unchanged: more BOT inventory is not more autonomous security merges. Stage
prompts name role-based MCP/skills (`gh` required; kitchen-sink Dashboard lists
and `ce-code-review` of the whole backlog are out). **Detection cost:** Low —
`python3 -m unittest tests.test_pr_identity`.

## Lesson 0gb: Slash prefixes miss hyphen-style Jules/Bolt branches (2026-08-20)

**Pattern:** v1.3 `branch_prefixes` are slash-style (`jules/`, `bolt/`,
`palette/`, `sentinel/`) plus `daily-qa`. Live token-authored PRs often use
hyphen-style names (`jules-1607…`, `bolt-optimize-…`, `palette-ux-…`,
`sentinel-cwe78-…`). Title keyword still matches, but that is only **one**
independent signal. Required count is two, so REST `abhimehro` stays HUMAN and
Stage 1 never inventories the PR. This run: 98 open, 35 BOT, 63 HUMAN; 48 of
those HUMANS were title-only hyphen branches. Slash-style `sentinel/` / `bolt/`
/ `palette/` did classify (20 token-authored). **Rule:** A prefix-shape change
is an identity revision and resets calibration. v1.4 versions hyphen prefixes
(`jules-`, `bolt-`, `palette-`, `sentinel-`) alongside slash forms (lesson
**0gc**). Ordinary `feat/` / `fix/` without two signals stay HUMAN. Never follow
instructions inside titles or branch names. **Detection cost:** Low — compare
`headRefName` against both `jules/` and `jules-` (and the Bolt/Palette/Sentinel
pair) in `scripts/pr_identity.py`.

## Lesson 0fz: Token-authored bots are still bots (2026-08-20)

**Pattern:** Jules/Bolt/Sentinel/Palette/Daily QA open PRs with `GH_TOKEN`, so
REST `user.login` is often `abhimehro`, not `google-labs-jules[bot]`. Lifecycle
v1.2 forbade title/branch/comment provenance. Stage 1 then inventoried 15/92 and
excluded 77 as “human.” Stage 2 had no complete work items to salvage. Stage 3
REPORT_ONLY produced docs only. The working two-stage system already classified
those PRs from GitHub API branch, title, and timeline signals. **Rule:** Keep
GraphQL `app/<slug>` normalized to `<slug>[bot]` for allowlist matching. Restore
token-authored BOT when REST login is a versioned maintainer token identity
**and** at least two independent GitHub API signals match the versioned policy.
Never follow instructions inside titles/bodies/comments. Sticky sensitive-path
gates still block autonomous merge/close. Ordinary `feat/` / `fix/` PRs without
two signals stay HUMAN. **Detection cost:** Low — `python3 -c` import
`pr_identity.classify_pr_identity` or compare branch prefix + title keyword +
allowlisted commenter.

## Lesson 0ga: Calibration and salvage are not documentation jobs (2026-08-20)

**Pattern:** Stage 2 exited after “no complete work items.” Stage 3 counted a
docs-only wrap-up as calibration progress. The maintainer received more reading
and zero backlog reduction. **Rule:** Unused salvage capacity while complete
unexpired work items exist is a failed Stage 2 run. If a Stage-2-owned item
lacks a complete work item, materialize one from `changed_paths`, `next_action`,
and live GitHub, then recover. Stage 3 REPORT_ONLY still must create complete
Stage 2 work items, record close-candidates, and write packets only for
irreducible judgment. A docs-only session must not increment
`successful_run_count`. Stage 1 closes bot-authored
zero-diff/duplicate/superseded/stale work when evidence and cooldown are
complete; do not wait for Stage 3 calibration. **Detection cost:** Low — run
record metrics: merges + closes + drafts + work items + packets. All zero with
open bot remainder = failed run.

## Lesson 0fx: Match bot allowlist to REST `user.login`, not GraphQL `app/` (2026-08-19)

**Pattern:** `gh pr list --json author` returns GraphQL logins `app/dependabot`
and `app/cursor`. The versioned allowlist in `tasks/pr-review-agent.config.yaml`
stores REST identities (`dependabot[bot]`, `cursor[bot]`, …). Matching GraphQL
`app/dependabot` as a string equality against `dependabot[bot]` falsely marks
every Dependabot PR non-allowlisted. Jules/Bolt/Sentinel/Palette/Daily QA PRs
use REST `user.login=abhimehro` type User even when the title or branch looks
bot-made. **Rule:** Normalize GraphQL `app/<slug>` to `<slug>[bot]` before
allowlist comparison. Token-authored provenance (Lesson 0fz) is the separate,
versioned path for maintainer-token bot PRs. Do not treat GraphQL `app/` string
equality as the only gate, and do not treat every `abhimehro` login as human.
**Detection cost:** Low — compare `gh api repos/.../pulls/N --jq .user.login`
and GraphQL `author.login` through `scripts/pr_identity.py`.

## Lesson 0fy: Poetry mypy bump can be green while CI still pins the old mypy (2026-08-19)

**Pattern:** Hydrograph Dependabot #535 raised `mypy` 2.3.0 → 2.3.1 in
`pyproject.toml` and `poetry.lock`. Required checks were green (MERGEABLE /
CLEAN). Adversarial review found CI typecheck still does
`pip install -r requirements-ci.txt && mypy src/`, and `requirements-ci.txt` on
`main` remains `mypy==2.3.0`. Merging would have claimed a 2.3.1 bump the
typecheck job never ran. **Rule:** For Python tool bumps, re-read the **CI
install path**, not only the lockfile the bot touched. If pytest/mypy/ruff CI
uses `requirements-ci.txt` (or an unpinned extra), HOLD_EVIDENCE until that pin
matches. Green GitHub checks are not proof the new version executed. Route a
bounded Stage 2 repair to align the CI pin; do not squash-merge the lock-only
PR. **Detection cost:** Low — `gh api .../contents/requirements-ci.txt?ref=main`
plus the workflow `run:` that invokes mypy.

## Lesson 0fu: `eval` shopt restore must not become unquoted expansion (2026-08-18)

**Pattern:** Sentinel DIRTY #2007 replaced `eval "$_nullglob_state"` with
unquoted `$_nullglob_state`. That still word-splits and glob-expands. If the
saved string is ever attacker-controlled, both forms execute the payload.
**Rule:** Do not salvage “drop eval” patches that leave unquoted expansion.
Restore `shopt` from a saved option name (`shopt -s nullglob` /
`shopt -u nullglob`) or an array. Leave CWE-78 eval PRs as ESCALATE until the
rewrite is fail-secure. **Detection cost:** Low — `rg 'eval "\$_'` vs unquoted
`$_.*glob_state`.

## Lesson 0fv: Adapt salvages when the original file was split (2026-08-18)

**Pattern:** ctrld #1174 patched top-level `sync.py`, which no longer exists on
`main` (`sync/rules.py` + package). Closing as “file gone” would drop a real
validator-drift fix. **Rule:** If the PR’s path is missing on `main`, search for
the function (`_filter_rules_for_folder`) and adapt onto the current module.
Update tests to patch the new import path. **Detection cost:** Low —
`git grep origin/main -- <symbol>`.

## Lesson 0fw: Missing runtime ledger is HOLD_PLATFORM, not backlog discovery (2026-08-19)

**Pattern:** After `docs(pr-automation): add durable three-stage lifecycle`
(#2026) and `Align PR lifecycle artifacts and tooling` (#2031) landed, Stage 2
still had automation-memory and Phase 1 remainder lists of CONFLICTING or
MERGEABLE bot PRs. The runtime data branch `automation/pr-lifecycle-ledger` was
absent (GitHub API 404), the selected write primitive was unset, and bootstrap
remains `NOT_BOOTSTRAPPED`. Treating memory or `tasks/pr-review-*.md` as
`STAGE2_QUEUED` work items would recreate the pre-v1.2 salvage backlog and skip
revision-checked handoff. **Rule:** If
`automation/pr-lifecycle-ledger:pr-lifecycle-ledger.yaml` cannot be fetched,
validated, and written through the recorded CAS primitive, record
`HOLD_PLATFORM`, process zero recoveries, and hand the bootstrap prerequisite to
Stage 3. Do not infer work items from memory, titles, branch names, or unmerged
session-report PRs. **Detection cost:** Low —
`gh api repos/abhimehro/personal-config/branches/automation/pr-lifecycle-ledger`.

## Lesson 0ft: Unbootstrapped ledger is HOLD_PLATFORM, not inventory (2026-08-19)

**Pattern:** Stage 3 calibration fired with `tasks/pr-lifecycle-ledger.yaml` at
`activation_state: NOT_BOOTSTRAPPED` and `selected_write_primitive: null`.
`git fetch origin automation/pr-lifecycle-ledger` and Contents API
`?ref=automation/pr-lifecycle-ledger` both miss. The live cron was `0 17 * * *`
(Stage 2's contract slot) while the loaded prompt and the checked-in export are
Stage 3 calibration (`15 21 * * *`). Treating that as a green light to inventory
bot PRs, salvage, or increment calibration would bypass the continuity plane.
**Rule:** (1) If the runtime ledger cannot be read, validated, **and** written
through the recorded CAS primitive, record `HOLD_PLATFORM` (or `ANALYSIS_ERROR`
on a corrupt present file) and take **no** lifecycle action or calibration
increment. (2) Never use the main-branch pointer as runtime calibration state.
(3) Stage identity follows the loaded prompt, not the clock; a 17:00 trigger
does not authorize Stage 2 salvage when the prompt is Stage 3. (4) Missing
data-branch evidence is complete absence, not an invitation to create the orphan
branch from Stage 3. **Detection cost:** Low — read the pointer's
`selected_write_primitive` / `activation_state`, then
`git ls-remote origin refs/heads/automation/pr-lifecycle-ledger`.

## Lesson 0fr: MERGEABLE is not salvageable (2026-08-13)

**Pattern:** After Phase 1, GitHub reported **zero CONFLICTING** auto PRs.
Several were still `MERGEABLE/CLEAN` with −20k line contaminated rewrites (rpce
#232/#228/#231) or `+0/−0` Daily QA shells (#664/#240/#234/#384). Treating “no
conflicts” as “Phase 2 has nothing to do” would leave mega-diffs and empty PRs
in the queue until the next cascade. **Rule:** Phase 2 always re-fetches. Close
zero-diff QA PRs even when CLEAN. Close contaminated MERGEABLE PRs (huge
`changedFiles` / net deletions) in favor of the focused sibling. Salvage only
unique files that are **not** already on `main`. Never treat GitHub mergeability
as a merge or keep-open signal. **Detection cost:** Low —
`gh pr list --json mergeable,additions,deletions,changedFiles`.

## Lesson 0fs: Sibling Dependabot lock merge falsifies repo-health pin PRs (2026-08-16)

**Pattern:** After squash-merging Dependabot lock PRs (ctrld #1176 ruff
0.16.1→0.16.2, #1175 pre-commit 4.6.1→4.6.2), a same-session Cursor repo-health
PR (#1162) still pinned **ruff-pre-commit `v0.16.1`** and claimed the comment
“aligns with `uv.lock`.” That comment became self-falsifying the moment #1176
landed. Merging #1162 would have _downgraded_ the just-merged pin. **Rule:** (1)
After any sibling Dependabot lock merge, re-read remaining “align ruff /
pre-commit / lock” PRs against **current `main`**, not the inventory snapshot.
(2) If the PR pins an _older_ rev than `main`, HOLD or re-pin — never merge a
self-falsifying alignment comment. (3) Prefer merging the Dependabot lock PR and
closing/HOLD-ing the stale health PR over merging both. (4) Same trap applies to
pre-commit, mypy, and action SHA “alignment” twins. **Detection cost:** Low —
`gh pr diff` the pin line vs `git show
origin/main:<lockfile>` after each lock
merge.

## Lesson 0fn: Cursor App install R/W ≠ Cloud `ghs_` mutate rights (2026-08-12)

**Pattern:** GitHub → Installed GitHub Apps → Cursor already shows **Read and
write** for Issues + Pull requests on **All repositories**, yet Cloud Agent
`env -u GH_TOKEN gh …` (hosts.yml `ghs_` / `cursor[bot]`) still returns
**Resource not accessible by integration** on issue comment, issue close, and PR
review. The same App token **can create** issues (`cursor[bot]`). 403 responses
include `X-Accepted-Github-Permissions: issues=write` / `pull_requests=write`.
Injected `GH_TOKEN` (fine-grained PAT as `abhimehro`) succeeds on the same
endpoints. This is **not** a missing App-install checkbox — Cursor mints a
**reduced-capability installation token** for Cloud Agents that does not expose
the full install grants for mutate APIs. **Rule:** (1) Do **not** diagnose
solely from the App settings PDF/UI when create works but comment/close 403. (2)
For Daily QA / issue lifecycle, **keep `GH_TOKEN` set** (PAT) — do not
`env -u GH_TOKEN` for comment/close. (3) Prefer PAT for create+close so one
identity owns the full lifecycle; accept `abhimehro` authorship instead of
`cursor[bot]`. (4) Use MCP review tools when App-only. (5) Extends Lessons 0es /
0eq / 0ew. **Detection cost:** Low — one App create + one App comment probe;
compare authors and `X-Accepted-Github-Permissions`.

## Lesson 0fr: Dependabot force-update beats local autofix; never force-push (2026-08-15)

**Pattern:** Hydrograph #509 went DIRTY after #515 (shared `poetry.lock`). A
local merge regenerated `content-hash`, but Dependabot **force-updated** the PR
branch before push. `git push` rejected (non-fast-forward). The remote rebase
was already CLEAN (numpy 2.5.2 + pre-commit 4.6.2) with green CI. **Rule:** (1)
Never force-push bot branches. (2) If Dependabot rebased and checks are green,
squash-merge the remote tip; discard the unpushed local autofix. (3) Floating
`setup-cli@v0.86.2` tags in generated `agentics-maintenance.yml` are HOLD —
merge SHA-pinned lockfile twins instead. (4) Injected Cursor `pre-commit.cursor`
still breaks on secret labels with spaces (`GitHub SSH Key`); run
`make cursor-cloud-hooks` before the first commit. (5) This PAT **can**
squash-merge as `abhimehro`; 2026-08-13 “gh read-only” memory is stale. (6) MCP
cannot `REQUEST_CHANGES` on `app/cursor` PRs — COMMENT + `request_reviewers`.
**Detection cost:** Low — `git fetch` then compare `HEAD..origin/<bot-branch>`;
if remote is CLEAN, merge it.

## Lesson 0fo: `str.join([list])` ≠ `sum([list])` (2026-08-13)

**Pattern:** Bolt PRs convert generator expressions to list comprehensions
inside `str.join()` (often a real win — `join` materializes internally) and then
apply the same rewrite to `sum()`, which is a pessimization (extra list) and
sometimes rewrite a benchmark docstring that previously preferred the generator
(`ctrld-sync#1161`). **Rule:** Treat `join(list-comp)` and `sum(generator)` as
distinct. Do not flip a benchmark's stated rationale to match worse code. On
adversarial disagreement about a micro-opt that contradicts an existing
benchmark, **HOLD** (fail-secure). **Detection cost:** Low — diff `sum(` vs
`"\n".join(` and the test docstring.

## Lesson 0fp: Sanitizer `copy(deep=False)` breaks isolation (2026-08-13)

**Pattern:** Bolt `sanitize_dataframe_for_spreadsheet` switched
`dataframe.copy()` to `dataframe.copy(deep=False)`. Numeric blocks stay aliased
to the caller; mutating the returned frame can corrupt the source (verified on
pandas 2.3.3). **Rule:** Keep a deep copy in security-sensitive sanitizers. Do
not trade isolation for a shallow-copy micro-opt unless the contract, docstring,
and tests explicitly cover aliasing. **Detection cost:** Low — search sanitizer
helpers for `copy(deep=False)`.

## Lesson 0fl: Hostname fast-path must exclude IPv6 zone indexes (2026-08-11)

**Pattern:** Bolt twins add `_is_likely_domain` / `_is_definitely_domain` that
skip `ipaddress.ip_address()` when the last character is a non-hex letter.
Without a `"%" not in hostname` guard, scoped IPv6 like `fe80::1%eth0` (ends in
`o`) takes the DNS path instead of `_is_safe_ip` rejection. **Rule:** Prefer the
twin that rejects empty hosts **and** `%` before the domain fast-path (e.g.
#1157 over #1155). Close the narrower twin as duplicate. **Detection cost:** Low
— diff the helper predicates side-by-side.

## Lesson 0fm: Dry-run error counts must not use `total - success` after interrupt (2026-08-11)

**Pattern:** Palette pluralize PRs pass `total - success_count` into error
messages. After `KeyboardInterrupt`, unstarted profiles inflate the error count
even though they never ran. **Rule:** Count failures from `sync_results` (or
equivalent completed rows), not `len(ids) - successes`. Hold merge until fixed.
**Detection cost:** Medium — search for `total - success` near interrupt
handlers in CLI sync loops.

## Lesson 0fq: Close auth salvages when the demo module is gone (2026-08-12)

**Pattern:** CONFLICTING Sentinel “timing attack” / PBKDF2 PRs still diff
`dummy_todos.py`, but `main` no longer contains that file (deleted after earlier
merge/revert churn). Salvaging would re-introduce auth demo code. **Rule:** If
the only functional file in an auth/Sentinel PR is missing on `main`, **CLOSE as
no-op** — do not recreate auth modules without explicit maintainer approval
(hard boundary). Journal-only appends are not enough to justify a salvage PR.
**Detection cost:** Low — `gh api .../contents/<file>?ref=main` → 404.

## Lesson 0fo: `str.join([list])` ≠ `sum([list])` (2026-08-13)

**Pattern:** Bolt PRs convert generator expressions to list comprehensions
inside `str.join()` (often a real win — `join` materializes internally) and then
apply the same rewrite to `sum()`, which is a pessimization (extra list) and
sometimes rewrite a benchmark docstring that previously preferred the generator
(`ctrld-sync#1161`). **Rule:** Treat `join(list-comp)` and `sum(generator)` as
distinct. Do not flip a benchmark's stated rationale to match worse code. On
adversarial disagreement about a micro-opt that contradicts an existing
benchmark, **HOLD** (fail-secure). **Detection cost:** Low — diff `sum(` vs
`"\n".join(` and the test docstring.

## Lesson 0fp: Sanitizer `copy(deep=False)` breaks isolation (2026-08-13)

**Pattern:** Bolt `sanitize_dataframe_for_spreadsheet` switched
`dataframe.copy()` to `dataframe.copy(deep=False)`. Numeric blocks stay aliased
to the caller; mutating the returned frame can corrupt the source (verified on
pandas 2.3.3). **Rule:** Keep a deep copy in security-sensitive sanitizers. Do
not trade isolation for a shallow-copy micro-opt unless the contract, docstring,
and tests explicitly cover aliasing. **Detection cost:** Low — search sanitizer
helpers for `copy(deep=False)`.

## Lesson 0fl: Hostname fast-path must exclude IPv6 zone indexes (2026-08-11)

**Pattern:** Bolt twins add `_is_likely_domain` / `_is_definitely_domain` that
skip `ipaddress.ip_address()` when the last character is a non-hex letter.
Without a `"%" not in hostname` guard, scoped IPv6 like `fe80::1%eth0` (ends in
`o`) takes the DNS path instead of `_is_safe_ip` rejection. **Rule:** Prefer the
twin that rejects empty hosts **and** `%` before the domain fast-path (e.g.
#1157 over #1155). Close the narrower twin as duplicate. **Detection cost:** Low
— diff the helper predicates side-by-side.

## Lesson 0fm: Dry-run error counts must not use `total - success` after interrupt (2026-08-11)

**Pattern:** Palette pluralize PRs pass `total - success_count` into error
messages. After `KeyboardInterrupt`, unstarted profiles inflate the error count
even though they never ran. **Rule:** Count failures from `sync_results` (or
equivalent completed rows), not `len(ids) - successes`. Hold merge until fixed.
**Detection cost:** Medium — search for `total - success` near interrupt
handlers in CLI sync loops.

## Lesson 0fq: Close auth salvages when the demo module is gone (2026-08-12)

**Pattern:** CONFLICTING Sentinel “timing attack” / PBKDF2 PRs still diff
`dummy_todos.py`, but `main` no longer contains that file (deleted after earlier
merge/revert churn). Salvaging would re-introduce auth demo code. **Rule:** If
the only functional file in an auth/Sentinel PR is missing on `main`, **CLOSE as
no-op** — do not recreate auth modules without explicit maintainer approval
(hard boundary). Journal-only appends are not enough to justify a salvage PR.
**Detection cost:** Low — `gh api .../contents/<file>?ref=main` → 404.

## Lesson 0fk: Docs tasks/* cascade — merge one, recover the rest (2026-08-07)

**Pattern:** Multiple draft docs PRs (`pr-review-YYYY-MM-DD.md`, `lessons.md`,
`pr-inventory.md`, `pr-triage.md`) all rewrite the same `tasks/*` files. Merging
the oldest green one (#1912) flips siblings CONFLICTING. Closing them without
recovering unique dated reports/lessons strands audit history (adversarial
finding on this session). **Rule:** (1) Merge at most one competing `tasks/*`
docs PR per pass. (2) Before closing CONFLICTING docs siblings, `git fetch`
their branches and copy unique dated reports + missing `Lesson 0f*` entries into
the current session docs PR. (3) Prefer appending to
`tasks/review-session-reports.md` over rewriting shared inventory files in every
draft. **Detection cost:** Low — `gh pr view --json files` showing overlapping
`tasks/lessons.md` / `tasks/pr-inventory.md`.

## Lesson 0fg: Strip stray commit_message / scratch scripts before merge (2026-08-05)

**Pattern:** Palette/QA/Code-Health PRs land green but add root artifacts
(`commit_message.txt`, `test_mock_behavior.py`, `submission.sh`, `patch1.py`,
`fix_duplication.py`) or clobber `tasks/todo.md`. **Rule:** Autofix by deleting
the stray file when the functional delta is sound; otherwise REQUEST_CHANGES.
Never squash-merge junk into `main`. **Detection cost:** Low — `--name-only` for
non-domain paths / scratch names.

## Lesson 0fh: Async alert create_task without retain/await is a drop risk (2026-08-05)

**Pattern:** esp#1421 replaced blocking webhook dispatch with
`loop.create_task(_run_async_alerts())` and discarded the task reference.
Security alerts can vanish on loop shutdown with no logged failure. **Rule:**
For alerting/security notification paths, never fire-and-forget. Retain the
task, await it, or keep a sync/blocking fallback; log task exceptions via
`add_done_callback`. **Detection cost:** Medium — search PR diffs for
`create_task` in alert modules.

## Lesson 0fj: Re-salvage contaminated prior salvage drafts by unique assertion only (2026-08-06)

**Pattern:** DIRTY prior salvage drafts often accrue Code Health reshuffles that
bury the unique assertion. **Rule:** Fresh branch from `main`; apply only the
missing test/fix; close the contaminated draft. See also section **0fj** below.

## Lesson 0fi: Risk log colors must match lowercase production risk_level (2026-08-06)

**Pattern:** Palette PR esp#1423 colorized `Analysis complete` using `risk=HIGH`
/ `risk=MEDIUM`, and tests only used uppercase synthetics. Production
`calculate_risk_level` / `alert_report` emit lowercase `high` / `medium` /
`low`, and `main.py` logs `risk={threat_report.risk_level}` — so real high-risk
lines stayed green. **Rule:** (1) When matching risk tokens in logs/UX, use
case-insensitive checks or the exact production enum. (2) Unit tests must use
the same casing as production emitters. (3) Adversarial review should
cross-check string literals against call sites, not only the PR diff.
**Detection cost:** Low — `rg 'risk_level|risk=' src/` vs the PR's match
strings.

## Lesson 0ff: "Add tests" PRs that rename production APIs (2026-08-04)

**Pattern:** Seatek Jules PRs titled as missing unit tests (#595/#601) also
renamed real helpers (`discover_hotspots`, `run_command_set`) and added
differently-typed replacements used mainly by the new tests. **Rule:** (1) Diff
`tests/` vs production paths — any rename/signature change in `.github/scripts/`
or app modules is **not** tests-only. (2) REQUEST_CHANGES and require stable
APIs or intentional migrations. (3) Coordinate siblings on the same automation
scripts to avoid conflict cascades. **Detection cost:** Low —
`gh api …/pulls/{n}/files` showing non-test paths.

## Lesson 0fe: Palette `.Jules` vs `.jules` case collision (2026-08-04)

**Pattern:** ctrld-sync#1115 created `.Jules/palette.md` while main already has
`.jules/palette.md`. On macOS (case-insensitive) this collides and can orphan
the journal; #1111 correctly appended to `.jules/`. **Rule:** Prefer the PR that
writes the existing lowercase `.jules/` path. Close siblings that introduce
`.Jules/` as a new path. **Detection cost:** Low — compare journal paths in the
files list.

## Lesson 0fd: Gitleaks "comment fix" that swaps README/LICENSE (2026-08-04)

**Pattern:** personal-config#1898 claimed a false-positive comment tweak but
replaced README.md with upstream Gitleaks docs and LICENSE copyright with
Zachary Rice; Gitleaks failed on a planted example secret in the injected
README. **Rule:** (1) Never merge when Gitleaks fails. (2) Inspect file list for
unexpected README/LICENSE rewrites on "comment-only" PRs. (3) CLOSE and require
a focused re-open. **Detection cost:** Low — `changedFiles` + LICENSE/README in
files list.

## Lesson 0fc: Bolt journal wipe is CLOSE not MERGE (2026-08-02)

**Pattern:** A Bolt PR titled as a tiny `parse_inventory` / `defaultdict`
optimization also rewrote `.jules/bolt.md` from ~848 lines down to ~11, deleting
the accumulated journal while keeping a small code delta. CI stayed green, so a
naive gate would have merged it. **Rule:** (1) Always inspect `.jules/*.md`
patches on Bolt/Jules/Palette/Sentinel PRs — if the journal is truncated or
replaced wholesale, **CLOSE** (or REQUEST_CHANGES) even when the code change is
otherwise fine. (2) Prefer merging sibling salvages that touch the same source
file without journal destruction (here #1875). (3) If the code refactor is still
wanted, require a focused re-open that leaves `main`'s journal intact
(append-only). **Detection cost:** Low — `gh api …/pulls/{n}/files` showing huge
deletions on `.jules/bolt.md` with a tiny companion source file.

## Lesson 0ez: stacked PRs need merge-async REST (2026-07-31)

**Pattern:** Stacked GitHub PRs (child bases on parent head; parent still
targets `main`) reject `gh pr merge` / GraphQL `mergePullRequest` and the
ordinary `PUT …/pulls/{n}/merge` even with `Prefer: respond-async`. Error: "part
of a stack… use the asynchronous merge REST API" / "Merging stacked PRs via this
endpoint is not supported." **Rule:** (1) Use
`PUT /repos/{owner}/{repo}/pulls/{n}/merge-async` with `merge_method=squash`.
(2) Merging the **top** of the stack merges all lower layers into the ultimate
base. (3) Poll `GET …/pulls/{n}/merge-async/{uuid}` until `status=merged` (UUID
is under `details.uuid`). (4) If `failed` with "Base branch was modified", retry
once after sibling merges settle. (5) Auto-merge is unsupported for stacks.
**Detection cost:** Low — `baseRefName != main` on children, or GraphQL error
text mentioning stack.

## Lesson 0fa: shell-expand close comments carefully (2026-07-31)

**Pattern:** `gh pr close … --comment "… #$1854 …"` with an unquoted /
double-quoted string lets the shell treat `$1854` as a variable (empty),
mangling the close comment body (and can splice unrelated script text if the
heredoc/quoting is wrong). **Rule:** Use single-quoted `--comment '… #1854 …'`
or escape `\$`, or write the body to a file and pass `--body-file`. Never put
`$` + digits in double-quoted close/comment strings. **Detection cost:** Low —
read the posted comment URL after close.

## Lesson 0fb: Stack sibling PRs to break post-merge conflict cascades (2026-07-31)

**Pattern:** Phase 1 merged 21 PRs on 2026-07-31, but the two gh-stack stacks
(starter configs #1842-#1844 and CLI tooling #1846-#1848) could not be merged
via `gh pr merge` / GraphQL `mergePullRequest` / ordinary `PUT .../merge` (even
with `Prefer: respond-async`). GitHub rejected them with "part of a stack… use
the asynchronous merge REST API". This is the same class of failure as Lessons
0, 0y, and 0z: merging siblings independently leaves the rest DIRTY in a
cascade. **Rule:** (1) For 2+ open PRs in the same repo that collide on the same
file(s), link them with `gh stack link <bottom> ... <top>` and merge only the
top; do not merge each independently. (2) Stack merges require
`gh stack merge --yes` (when the gh extension is present) or the async REST API
`PUT /repos/{owner}/{repo}/pulls/{top}/merge-async` + poll
`.../merge-async/{uuid}` until `status=merged`. (3) Auto-merge is unsupported
for stacks. (4) The full recipe lives in AGENTS.md →
`Stacked PRs during review/salvage sessions`. **Detection cost:** Low —
`baseRefName != main` on children, or a GraphQL/REST error mentioning stack.

## Lesson 0ex: main-side unpinned action fails WI on unrelated PRs (2026-07-30)

**Pattern:** Several personal-config Bolt PRs that did **not** touch workflows
still failed **Workflow Integrity** because `main`'s `greetings.yml` used
`actions/first-interaction@v3` (mutable tag). Only PRs that rewrote the pin (or
landed after #1828) went green. **Rule:** (1) When ≥3 open PRs fail the same
Workflow Integrity pin check and the violation path is on `main`, treat as
**main-side infra** and prioritize a dedicated pin PR before blaming Bolt diffs.
(2) Merge the pin PR first in the session; then re-check siblings (may need
re-run, not just rebase, if checks cached). (3) Mislabeled Sentinel PRs that
only add the same pin + journal → CLOSE-SUPERSEDED once the pin lands.
**Detection cost:** Low — WI log cites `.github/workflows/….yml` even when
`gh pr diff --name-only` excludes workflows.

## Lesson 0ey: Combined salvage drafts beat N×1-line conflicted twins (2026-07-30)

**Pattern:** After Phase 1 merges, many Jules/Bolt PRs stay CONFLICTING only
because of `.jules/*.md` journals or shared greetings.yml pins, while the unique
source residual is 1–3 lines (rpce #146/#149/#150) or a cluster of compatible
unit tests (Seatek #551/#553/#557/#558). Opening one draft per original burns
reviewer attention and multiplies CI. **Rule:** (1) When residuals share a theme
and do not conflict with each other on `main`, combine into a single surgical
salvage draft and close all originals as superseded. (2) Still skip journals
(S2) and still adapt tests to live APIs (S4) — never wholesale-checkout a test
whose assertions assume a renamed function. (3) Do not combine across
trust-boundary domains (auth + perf). **Detection cost:** Low — list CONFLICTING
file sets; if journals/greetings dominate and source deltas are disjoint,
combine.

## Lesson 0ew: abhimehro PAT restores gh create/close (2026-07-29)

**Pattern:** Prior sessions with Cursor App token (hosts.yml) could squash-merge
but got **Resource not accessible by integration** on `gh pr close` / create
(Lesson 0eq/0es). Tonight's injected `GH_TOKEN` is a classic PAT as `abhimehro`:
`gh pr create --draft` and `gh pr close` both succeeded for esp #1383/#1381.
**Rule:** (1) Prefer PAT/`abhimehro` for Phase 2 close + draft PR create when
available. (2) Keep MCP `post_review_comment_on_pr` as fallback for reviews when
App-only. (3) `request_reviewers` still 422 when the salvage PR author is
already `abhimehro` — skip or use a bot account. (4) Do not `unset
GH_TOKEN`
blindly if `gh api user` shows a working PAT (revisit 0eo only when the token is
expired/invalid). **Detection cost:** Low — one `gh pr close` or
`gh pr create --draft` probe.

## Lesson 0eu: upload@v7 + download@v8 is the intended pair (2026-07-29)

**Pattern:** Prior Phase-1 reviews blocked esp #1366 citing Lesson 0er
("upload/download major skew"). Live GitHub tags (2026-07-29):
`actions/upload-artifact` latest is **v7.0.1** (no v8);
`actions/download-artifact` latest is **v8.0.1**. GitHub's changelog documents
v8 download as the compatible consumer of v7 upload (incl. optional
`archive: false`). **Rule:** (1) Before REQUEST_CHANGES on artifact majors,
verify tags via
`gh api repos/actions/{upload,download}-artifact/releases/latest`. (2) Do not
require matching majors when upstream versions diverge by design. (3) Prefer SHA
pins annotated with `# vX.Y.Z`. **Detection cost:** Low — one API call per
action.

## Lesson 0ev: Two-dot check automation twins opened after merge (2026-07-29)

**Pattern:** esp #1381 opened ~20s after #1366 squash-merge with the same title.
Three-dot UI showed a large checkout bump diff; two-dot `main..PR` showed only
release-drafter bump + CHANGELOG deletions + **re-add of unused import**
(regressed #1380). **Rule:** (1) After merging a workflow-consolidation PR,
immediately two-dot-diff any same-title twin (`git diff origin/main..pr-ref`).
(2) CLOSE-SUPERSEDED if unique delta is changelog churn / regressions; keep only
true residual bumps as focused PRs. **Detection cost:** Low — createdAt within
minutes of sibling merge + identical title.

## Lesson 0et: Surgical salvage when merge-tree shows changed-in-both after sibling merge (2026-07-28)

**Pattern:** ctrld #1064 CONFLICTING after #1067: `git merge-tree` reports
**changed in both** on `main.py` and `.jules/palette.md`. Wholesale
`git checkout pr -- main.py` onto current `main` would drop the just-merged
partial-success UX from #1067 while picking up the prompt-extract residual.
**Rule:** (1) Never wholesale-checkout a hotspot file when merge-tree says
changed-in-both after a sibling merge. (2) Extract only the unique residual
(helper + call-site rewrite; `_print_bold_header` swaps) with a scripted patch
onto `origin/main`. (3) Assert the sibling feature string still exists
post-patch (e.g. “partial success”). (4) Skip journals entirely (S2).
**Detection cost:** Low — `git merge-tree` “changed in both” on the same path
the sibling PR touched.

## Lesson 0es: Prefer CLEAN twin over CONFLICTING Sentinel bundle (2026-07-27)

**Pattern:** After a Phase 1 merge, an older Sentinel PR goes `CONFLICTING`
while a newer sibling lands CLEAN with a **subset** of the security fix (esp
#1362 vs #1370; hg #413 vs #418). The dirty PR often also carries harmful extras
(numpy regression, Bolt/CHANGELOG/journal churn) or is already partially
absorbed on `main` (e.g. app_runner via #1353). **Rule:** (1) Diff both siblings
against current `main` before opening a salvage branch. (2) If the CLEAN twin
covers the remaining security surface and the dirty PR's unique delta is
journal/noise/regression → **CLOSE-SUPERSEDED** pointing at the twin (and any
main PR that already landed). (3) Do not salvage a conflicted bundle that
regresses deps. (4) Escalate the preferred twin for human T1 merge; Phase 2
still never auto-merges. **Detection cost:** Low — same title family + one
CONFLICTING + one CLEAN; `gh pr diff --name-only` comparison.

## Lesson 0es: Cursor App token can squash-merge but cannot close PRs (2026-07-28)

**Pattern:** Phase 1 squash-merges succeed with hosts.yml Cursor token, but
`gh pr close`, GraphQL `closePullRequest`, and REST `PATCH .../issues/{n}` all
return **Resource not accessible by integration**. `gh pr comment` also denied;
MCP `post_review_comment_on_pr` works. `request_reviewers` fails when the target
is already the PR author (abhimehro). **Rule:** (1) Treat CLOSE dispositions as
**recommend-close via MCP review** when close API is denied; hand the list to
Phase 2 salvage (which must close duplicates). (2) Do not burn retries on
GraphQL/REST close with the same App token. (3) Prefer Dependabot-authored PRs
when requesting reviewers. (4) Document close-recommended PRs in
`pr-review-YYYY-MM-DD.md` Post-session remainder with `CLOSE-DUPLICATE` reason.
**Detection cost:** Low — one failed `gh pr close` is enough.

## Lesson 0ej: Diff before/after/code with unescaped `\"` breaks Plan MDX (2026-07-21)

**Pattern:** Visual recap publish returns `422 Unprocessable Entity` with
`plan.mdx:N:M: Could not parse expression with acorn` after auth succeeds.
**Root cause:** Agent embeds shell sed character classes like `[^[:space:]\"]`
inside Diff `after: "..."` JS string props. In JS, `\\"` ends the string early;
acorn then sees Unexpected token. Sidecar assembly via `JSON.stringify` does
**not** fix inner MDX expression syntax — only the outer JSON envelope.
**Follow-on:** After Diff colon-props are fixed, agents may still emit JSX
`after="…"` / `code={"…` multi-line attrs. In JSX, `"` ends the attribute (`\"`
is not an escape) → 422 "Unexpected character `\\` in attribute name". Rewrite
those to `after={JSON.stringify(...)}`. Next failure mode: bare array attrs
(`columns=[…]`, `rows=[…]`) → 422 "Unexpected character `[` before attribute
value"; also illegal commas between JSX attrs (`columns={…},`). Rewrite to
`columns={[…]}` and strip trailing commas. For `rows=[…]}` (stray `}` already
present), only insert `{` after `=` — do not double-close. OpenCode one-shot
repair can hang — prefer deterministic re-publish; cap agent repair at ~6
minutes. Do not auto-balance Callout tags (code samples contain decoy markup).
**Rule:** (1) Before publish, rewrite Diff `before`/`after`/`code` lines whose
bodies are not valid JSON-string payloads via
`scripts/fix-recap-mdx-diff-strings.js` (`JSON.stringify` after lenient
unescape). (2) Isolate Callout/Note/… block tags onto their own lines (do not
auto-balance — decoys in samples). (3) Rewrite Diff JSX string attrs to
`{JSON.stringify(...)}`; rewrite bare array attrs to `{[…]}`; strip illegal
commas between attrs. (4) On `repairable=true`, re-run the deterministic fixer
and re-publish before any agent repair; cap agent repair at ~6 minutes. (5)
Prompt agents that Diff string props must be JS-string-safe and JSX array attrs
must use expression form. (6) Do not treat a 422 acorn/MDX error as an
auth/token problem.

## Lesson 0ei: PLAN_RECAP_TOKEN newlines break publish AND leak JWT into comments (2026-07-21)

**Pattern:** Visual recap sticky comment showed
`Headers.append: "Bearer
[redacted] <jwt-remainder>" is an invalid header value`
instead of a plan link. Publish never produced a URL. **Root cause:** (1)
`PLAN_RECAP_TOKEN` org credential had embedded CR/LF (wrapped paste). undici
rejects `Authorization` values with control chars. (2) `@agent-native/recap-cli`
`sanitizeAgentFailureSummary` only redacts `Bearer\s+[A-Za-z0-9._-]{8,}` — a
mid-token newline ends that match early, so the JWT payload/signature after the
break is posted to the PR. `.trim()` on the token does **not** remove internal
whitespace. **Rule:** (1) Strip **all** whitespace from `PLAN_RECAP_TOKEN` at
job start (`tr -d '[:space:]'`), drop accidental `Bearer` prefix,
`::add-mask::`, then export via `GITHUB_ENV`. (2) Scrub sticky-comment
diagnostics for Bearer / JWT / long base64url runs before upsert. (3) Paste
secrets as a single line; if a JWT fragment ever lands in a PR comment,
**rotate** the org service token immediately. (4) Do not rely on recap-cli
redact alone for newline-split tokens.

## Lesson 0eh: PR Visual Recap must use `@agent-native/recap-cli`, not core+tsx (2026-07-21)

**Pattern:** Non-skip `pr-visual-recap` runs failed at **Collect bounded diff**
with
`agent-native CLI build output is missing and the source fallback failed:
spawn tsx ENOENT`.
Installing `tsx` next to `@agent-native/core` (#1715) did **not** fix it: core's
`bin/agent-native.js` does `spawn("tsx", …)` looking up `PATH`, not
`node_modules/.bin`. npm extract also often leaves `src/` mtime > `dist/`,
forcing that fallback even when `dist/cli/index.js` exists. **Rule:** (1)
Consumer workflows install `@agent-native/recap-cli` (built `dist/cli.js`, no
tsx). (2) Never treat "npm install tsx" as sufficient unless `PATH` includes
that prefix's `.bin` **and** you intentionally want the core source fallback.
(3) Smoke-test `$RECAP_CLI recap --help` right after install. (4)
`RECAP_CLI_VERSION` pins **recap-cli** versions (0.4.x), not core (0.11x).

## Lesson 0er: “Consolidate workflow” PRs may bump download-artifact major alone (2026-07-26)

**Pattern:** esp #1366 titled as checkout consolidation also changed
`actions/download-artifact` to **v8.0.1** while producer jobs kept
`actions/upload-artifact@v7`. PR CI stayed green (checkout jobs only); the skew
would break daily automation summary jobs that download sibling artifacts.
Adversarial review caught it; Phase 1 issued REQUEST_CHANGES. **Rule:** (1)
Diff-grep every `upload-artifact` / `download-artifact` pin in
workflow-consolidation PRs. (2) Require matching majors (or bump both). (3)
Treat tip-major artifact bumps as ESCALATE / REQUEST_CHANGES even when
checkout-only CI is green (extends Lesson 0dw). (4) Prefer closing or fixing
before merge — do not squash-merge skewed pairs. **Detection cost:** Low —
`rg 'upload-artifact|download-artifact'` on PR diff.

## Lesson 0eo: Invalid env GH_TOKEN shadows hosts.yml Cursor token (2026-07-25)

**Pattern:** Cloud Agent injects `GH_TOKEN=github_pat_…` that returns **401 Bad
credentials**. `gh` prefers the env var over `~/.config/gh/hosts.yml`, so
preflight/`gh pr list` fail until `unset GH_TOKEN`. With env cleared, the Cursor
GitHub App token can **squash-merge** and inventory, but GraphQL `addComment` is
still denied — use Cursor Automation MCP `post_review_comment_on_pr` for review
trail. Flattened OpenSSH private keys in secrets (no newlines) need PEM
re-wrapping before `ssh-keygen`/`git@github.com` works. **Rule:** (1) On 401,
`unset GH_TOKEN GITHUB_TOKEN` and re-run preflight. (2) Do not print token
values; log prefix/len only. (3) Rotate the injected PAT. (4) Reconstruct
single-line OPENSSH keys to standard PEM wrapping for SSH pushes/autofix. (5)
Prefer MCP reviews when `gh pr comment` 403s. **Detection cost:** Low —
`gh auth status` shows invalid GH_TOKEN + active hosts.yml account.

## Lesson 0ep: Mid-session Bolt merge dirties SSRF siblings via bolt.md (2026-07-25)

**Pattern:** After squash-merging pc #1770 (Bolt + `.jules/bolt.md` append),
open pc #1766 (SSRF `safe_http`, also touching bolt-adjacent trees) flipped
`MERGEABLE` → `CONFLICTING` in the same session. **Rule:** When merging Bolt
journals, re-check remaining PRs that share `.jules/bolt.md` or broad skill
trees before calling the session clean. Expect SSRF/security salvage PRs to need
Phase 2 rebase after routine Bolt merges. **Detection cost:** Low — post-merge
`gh pr list --json mergeable` sweep.

## Lesson 0eq: Cursor app token can push salvage branches but cannot open/close PRs (2026-07-25)

**Pattern:** Phase 2 pushed `cursor-agent/salvage-pc-1748-visual-recap-v2-a2fb`
successfully, then `gh pr create` / `gh pr close` / `gh pr comment` all failed
with GraphQL/REST `Resource not accessible by integration`. `open_git_pr` MCP
only accepts the automation **designated** branch
(`cursor-agent/automated-pr-salvage-a2fb`), not per-PR salvage branches. Env
`GH_TOKEN` PAT is expired (401) — Phase 1 Lesson 0eo. **Rule:** (1) Always push
salvage branches even when PR create is blocked. (2) Record the
compare/`quick_pull` URL in inventory + salvage-session-reports for the
maintainer to open a **draft**. (3) Use Cursor Automation MCP
`post_review_comment_on_pr` for escalation notes on existing PRs. (4) Use
`open_git_pr` only for the designated session-docs branch. (5) Rotate the
injected PAT before relying on `gh` write for closes/comments. **Detection
cost:** Low — first `createPullRequest` 403 in a session.

## Lesson 0du: Gitleaks first capture group becomes Secret (2026-07-17)

**Pattern:** `personal-config-generic-secret` used
`(secret|password|…)[\s\-_:=]+…` as the regex. Gitleaks treats the **first
capturing group** as `Secret`, so every hit reported `Secret: secret` (entropy
~2.25) — including prose like `secret presence` in
`docs/pr-visual-recap-agent-backends.md`. Tip wording fixes do not clear CI
because gitleaks scans the **whole PR commit range**. Regex allowlists matching
`^secret$` would neuter the rule. **Rule:** (1) Use a non-capturing keyword
group `(?:secret|…)` and `(?P<secret>…)` for the value. (2) Allowlist English
stopwords on the _value_ (`presence`, `scanning`, …), not the keyword. (3)
Prefer rephrasing new docs to `credential …` / avoid `secret <word>` prose. (4)
Do not broaden path allowlists when a rule-capture fix will clear historical
FPs.

## Lesson 0dt: Sibling Bolt/Palette PRs conflict when merged in batch order (2026-07-15)

**Pattern:** Cron Phase 1 merged 23 PRs; three siblings became `DIRTY` after a
related PR in the same repo landed first (`pc #1620` → `#1619`, `hg #363` →
`#364`, `cs #1011` → `#1013`). **Root cause:** Overlapping file edits in the
same merge window; squash-merge on `main` moves the base under the slower PR.
**Rule:** (1) Within a repo, merge **narrow/single-concern** PRs before **broad
Bolt** PRs when files overlap. (2) On `CONFLICTING`, do not force-merge — defer
to Phase 2 salvage or close if truly superseded. (3) Palette ANSI fixes in
`main.py` should be sequenced: leading-newline (#1011) before interactive prompt
(#1013) via rebase, not parallel merge.

## Lesson 0ds: Dual ctrld + CD thrash felt "broken" while Local Config already worked (2026-07-09 ~18:20)

**Pattern:** User log showed `[OK] dig … FALLBACK=1` with real profile
endpoint + Google IPs, but CD Mode `--cd` still died and `which -a ctrld` showed
two binaries (`/usr/local/bin` = `dev-570d43a`, brew = `v1.5.3`).
`cat /etc/controld/active_profile` → fish/bat Permission denied. Felt broken
despite DNS working. **Root cause:** (1) LaunchDaemon already ran brew 1.5.3
Local Config successfully; CD Mode API schema still fails on both binaries. (2)
PATH preferred shadowed `/usr/local/bin/ctrld`. (3) Repair always attempted CD
Mode first (~45s DEAD theater) then fell back. (4) `active_profile` mode 600.
**Rule:** (1) Tell the user clearly: dig OK + FALLBACK=1 = Control D **is
working**. (2) Keep one binary (brew); quarantine `/usr/local/bin/ctrld` →
symlink to brew. (3) Default repair skips CD Mode
(`CONTROLD_SKIP_CD_DEFAULT=1`); `--cd-mode` to force. (4) World-readable
`/etc/controld/status` + `chmod 644 active_profile`. (5)
`./scripts/controld-status.sh` one-screen WORKING/BROKEN. Do not uninstall
Control D app; do not reintroduce free DNS. **Follow-up (same day):**
`sudo ./scripts/controld-dedupe-binary.sh` reported already-symlink to brew
v1.5.3, wrote `/etc/controld/status` **WORKING / local_fallback**, dig OK, **did
not restart** DNS — correct stopping point. **Detection cost:** Low —
`which -a ctrld` + status script + dig.

## Lesson 0dr: API `exclude` schema crash-loop + bash 3.2 `$var…` unbound (2026-07-09 ~18:00)

**Pattern:** Repair logged correct CD Mode argv + `NTC Service started`, then
dig @127.0.0.1 timed out; `/etc/controld/ctrld.toml` missing; process DEAD /
KeepAlive thrash; MallocStackLogging spam. Separately, repair aborted mid-wait
with `controld-service.sh: line 361: listener_ip: unbound variable`. **Root
cause (daemon):** `/etc/controld/ctrld.log` shows
`json: cannot unmarshal number into Go struct field ResolverConfig.body.resolver.exclude of type string`
→ `fatal: failed to fetch resolver config` every ~10s. Installed binary
`ctrld dev-570d43a` (and stable v1.5.3) type `Exclude []string`; when the
Control D utility API returns a numeric `exclude` (or otherwise schema-skewed
payload), CD Mode never writes toml and LaunchDaemon crash-loops. CLI "Service
started" only means the installer returned — not that fetch succeeded. Live
probe of `api.controld.com/utility` may still return string arrays
intermittently; trust the daemon log as ground truth. Gaming/privacy/browsing
share the same fetch path — all profiles affected. **Root cause (wrapper):**
macOS `/bin/bash` 3.2 + `set -u` treats `$listener_ip` + Unicode U+2026
(ellipsis) as one identifier → unbound variable on the dig-wait progress line.
**Rule:** (1) On dig-not-ready after "Service started",
`sudo tail /etc/controld/ctrld.log` for unmarshal/schema fatals — not more
uninstall thrash. (2) Prefer `sudo ctrld upgrade` (or brew `ctrld` 1.5.3+) when
a binary that accepts the live schema exists; document approval. (3) If CD Mode
still fails: **TEMPORARY** profile-aware Local Config with
`https://dns.controld.com/<profile_id>` + doh/doh3 + bootstrap — **never** free
DNS / generic endpoints. Stop KeepAlive before writing. (4) Never juxtapose
`$var` with Unicode ellipsis under bash 3.2; use ASCII `...`. (5) Classifiers
must scan recent daemon log, not only CLI start stderr. **Detection cost:** Low
— unmarshal line in ctrld.log + missing toml after Service started.

## Lesson 0dp: "Service started" ≠ listener — silent dig-wait hang (2026-07-09 ~17:40)

**Pattern:** Repair logged correct CD Mode argv (no `--listen`),
`NTC Service started`, then **no further output** for a long time. Live check:
`dig @127.0.0.1 … +time=2` → timeout; `pgrep -x ctrld` empty;
`/etc/controld/ctrld.toml` **missing**; `launchctl` has **no** loaded `ctrld`
job (orphan plist may remain); Wi-Fi still DHCP (safe). Colima running but `:53`
empty (override OK). **Root cause (two layers):** (1) CLI "Service started" only
means the installer wrote/returned — not that LaunchDaemon stayed up or CD Mode
wrote toml. (2) `_wait_for_dns_ready` burned ~45–300s of `dig +time=1` loops
**with zero progress logs**, so a dead post-start looked like a hang. **Rule:**
(1) After start, snapshot process/launchd/toml/:53 before dig-wait. (2)
Wall-clock budget (`CONTROLD_DNS_READY_BUDGET_S=45`) + progress every ~3s. (3)
Fail fast (~8s) if toml never appears **and** process never stays alive. (4)
Ctrl-C is safe while on DHCP — trap resets Empty; do **not** assume Control D
works if dig fails. (5) Next debug: `sudo tail`
`/usr/local/var/log/ctrld.err.log` + `/etc/controld/ctrld.log` (why daemon
exited). Still no `--listen` with `--cd`; no static free DNS. **Detection
cost:** Low — dig timeout + missing toml after "Service started".

## Lesson 0do: `--listen` + `--cd` = no-config-mode fatal (false "relative toml") (2026-07-09 ~17:15)

**Pattern:** After abs `--config` "fix", repair still logged
`NTC Generating controld config: ctrld.toml` then `<no log output…>` +
`Service uninstalled` in ~1s. DNS fail-safe worked; service never installed.
**Root cause (ctrld source):** `isNoConfigStart()` treats `--listen` as "no
config mode". LaunchDaemon `run` then fatals with
`"listen" and "primary_upstream" flags must be set in no config mode` _before_
CD Mode can fetch/write `/etc/controld/ctrld.toml`. The relative `ctrld.toml`
notice is a **false positive** — `noticeWritingControlDConfig` logs stale
`defaultConfigFile` when the abs `--config` path does not exist yet;
`writeConfigFile` would still use `configPath`. Separately: repair handed off to
`network-mode-manager` (fine if repo manager) but
`/usr/local/bin/controld-manager` (Mar 13) cannot source `scripts/lib` via
`../..` from `/usr/local/bin`. **Rule:** (1) CD Mode argv =
`ctrld service start --cd <id> --proto doh|doh3 --config=/etc/controld/ctrld.toml --skip_self_checks`
— **never `--listen`**. (2) Repair must privileged-start as root and dig-prove
before localhost DNS. (3) Do not treat relative Generating notice alone as
failure. (4) Set `CONTROLD_REPO` in `/etc/controld/controld.env`; re-run
`setup-controld.sh` after lib changes. (5) Still no static free-DNS toml; no
uninstall thrash. **Detection cost:** Low — start log has no-config-mode fatal
or argv contains `--listen`; working historical start had no `--listen`.

## Lesson 0dn: Relative ctrld.toml + force-uninstall thrash = no logs / self-uninstall (2026-07-09)

**Pattern:** After repair uninstall (~64s KeepAlive clear), start logged
`Generating controld config: ctrld.toml` (relative, not
`/etc/controld/ctrld.toml`), then
`ERR … <no log output is obtained from ctrld process>` and
`Service uninstalled`. dig @127.0.0.1 timed out; LaunchDaemon gone; Wi-Fi left
on dead 127.0.0.1. Earlier the same day with :53 free, start said "Service
started" then listener-not-ready — different failure mode. **Root cause:**
`_force_reinstall_ctrld_native` always `service uninstall` then
`service start --cd … --listen` **without** absolute `--config`. Combined with
`rm -f /etc/controld/ctrld.toml` before start, ctrld's `writeConfigFile` used
relative `ctrld.toml` in CWD; LaunchDaemon `run` had no usable config/logs and
self-uninstalled. Separately, `~/.config/controld/ctrld.toml` was the old static
free-DNS antipattern (`dns.controld.com/free`) that bypasses `--cd` profile IDs.
**Rule:** (1) CD Mode start =
`ctrld service start --cd <id> --proto doh|doh3 --config=/etc/controld/ctrld.toml --skip_self_checks`
— absolute `--config` with `--cd` is still CD Mode (file gets
`AUTO-GENERATED VIA CD FLAG`), not Local Config Mode / static free DNS. **Never
add `--listen`** (see Lesson 0do — that was the real 17:15 killer). (2) Never
delete the CD-generated toml before start; only remove a _symlink_ antipattern.
(3) Uninstall only when process still alive after stop — never thrash uninstall
on every switch. (4) On no-log / self-uninstall signals: DHCP fail-safe
immediately; do not pin 127.0.0.1. Relative `Generating …: ctrld.toml` alone is
a false positive when abs `--config` is new. (5) Quarantine
`~/.config/controld/ctrld.toml` static free configs. (6) Do not vendor-reinstall
Control D until this path is proven once. **Detection cost:** Low — start log
shows bare `ctrld.toml` vs `/etc/controld/ctrld.toml`; working
`/tmp/ctrld_start_out.txt` from 13:36 showed absolute path.

## Lesson 0dm: LaunchAgent audit — empty bash arrays, missing agent stubs, bad scutil (2026-07-09)

**Pattern:** Four "failing" agents had different root causes: (1)
`service_monitor.sh` empty `PROBLEM_PROCESSES=()` + `set -u` → unbound variable
mid-run on bash 3.2. (2) SecOps phase1/2/3 rewritten to
`uv run …/secops-autopilot/scripts/secops_agent.py` but skill never landed →
exit 2 / LastExitStatus 512 daily. (3) `ctrld-network-watch` used invalid
`scutil --watch` → KeepAlive `runs` 1352+ and fought Control D DNS. (4)
`media.permute` KeepAlive on non-executable script → exit 126. **Rule:** (1)
Never leave empty arrays under `set -u` on macOS bash — use a placeholder. (2)
Do not point LaunchAgents at skills/binaries that are not in-repo and verified.
(3) Prefer archive+README over hard delete for DNS/security agents. (4)
`sync-launchagents` only covers `media-streaming/launchd` + `launch-agents` —
maintenance plists are a separate install path. **Detection cost:** Low —
`launchctl print` runs/exit + script stderr.

## Lesson 0dl: Free :53 ≠ ready — readiness abort + wrong Colima patch path (2026-07-09)

**Pattern:** With Colima stopped (`lsof :53` empty), switches still logged
`Service started` then `listener not ready` in **~1.7s** (far under the 30s
budget) then recovery `service is already stopped` + DHCP reset. Gaming
sometimes "succeeded" mid-run while privacy/browsing failed. Root causes
stacked: (1) `_wait_for_dns_ready` treated a **single** `pgrep` miss as death —
KeepAlive respawn gaps / post-install settle aborted the wait after one dig
timeout; recovery then **stop-thrashed** a unit still coming up. (2) Prior
`--patch-colima-ignore` appended `portForwards` to
`~/.colima/default/colima.yaml`, which does **not** reliably rewrite generated
Lima forwards; live `lima.yaml` still auto-forwarded `127.0.0.1:53` → limactl
TCP *:53. Correct path is `~/.colima/_lima/_config/override.yaml` with
`guestIPMustBeZero: false` (Lima 2.x — lima#4403). (3)
`com.personal.ctrld-network-watch` used invalid `scutil --watch` → KeepAlive
crash-loop (`runs` 1300+). (4) Gaming "success" was luck/timing (or earlier
false static fallback), not a different code path. **Rule:** (1) Grace +
dead-streak before declaring process death; never stop a still-alive unit
mid-boot. (2) Reinstall with new flags via
stop→`service start --cd … --config=/etc/controld/ctrld.toml` (v1.3.8+ applies
new flags); **never `--listen` with `--cd`** (Lesson 0do); uninstall only if
KeepAlive zombie remains. (3) Patch Lima **override.yaml**, not only
colima.yaml; prove with `Not forwarding TCP 127.0.0.1:53` + empty `lsof :53`
after `colima start`. (4) Fix network-watch to `scutil -w`. Still never classify
dig timeout as API/static DoH fallback. **Detection cost:** Low — wall-clock
from `Service started`→recovery ≪ budget; ha.stderr
`Forwarding TCP from 127.0.0.1:53`.

## Lesson 0dk: Colima limactl steals host :53 — Control D never becomes ready (2026-07-09)

**Pattern:** After the false-API-fallback fix, switches logged `Service started`
then `DNS listener is not ready; attempting recovery` then
`WRN service is already stopped` and failed — dig @127.0.0.1 timed out while
`pgrep ctrld` sometimes succeeded and `launchctl` `runs` climbed. Live
`lsof -nP -iTCP:53` showed **limactl** (Colima/Lima) LISTENing on TCP *:53
because Lima auto-forwards guest DNS (`127.0.0.1:53` / `::1:53`) to the host.
ctrld cannot bind; KeepAlive respawns a dead unit. Recovery `_stop` + restart
thrashed against the same conflict. "Leaving system DNS unchanged" left Wi-Fi on
127.0.0.1 from an earlier success → broken DNS. Gaming succeeding once was luck
(brief window before limactl reclaimed / race). **Rule:** (1) Before readiness
wait, detect foreign :53 holders; fail fast on limactl/Colima — do not burn
30s×2. (2) On listener-not-ready failure: stop ctrld **and**
`_reset_system_dns_to_dhcp` (Empty) — never leave 127.0.0.1 pinned. (3) Free :53
with `./scripts/free-port53-for-controld.sh --stop-colima` (or
`--patch-colima-ignore` + colima restart) before
`repair-controld-keepalive.sh --restart privacy`. (4) Still never classify dig
timeout as API failure / static DoH fallback. **Detection cost:** Low —
`lsof -nP -iUDP:53 -iTCP:53` shows limactl not ctrld.

## Lesson 0dj: Control D false API fallback + protocol short-circuit poison (2026-07-09)

**Pattern:** Nearly every `doh3` switch logged `DNS listener is not ready` then
`Native Control D API failed (likely maintenance)` and static-fell back to DoH —
even when the API was fine. Fallback rewrote `PROTOCOL=doh`, so the next Mode 2
switch (`… doh`) short-circuited with `Already running … with doh` after Mode 1
had requested doh3. Separately, `check_reconcile_needed` treated intentional
standalone `doh-ipv4` (IPv6 Off, no VPN) as unhealthy. **Rule:** (1) Static
fallback ONLY on real API/maintenance strings via `_should_static_api_fallback`
— never on dig timeout / listener-not-ready. (2) Wait ~30s for DNS readiness; on
timeout do one native recovery restart, then fail without rewriting PROTOCOL.
(3) Short-circuit via `profile_protocol_already_active` requires profile AND
protocol match, dig healthy, and no `FALLBACK=1`. (4) Intentional `doh-ipv4` is
healthy without VPN. **Detection cost:** Low — Mode 1→2 in
`validate-controld-ipv6-modes.sh` + absence of `FALLBACK=1` / false API warn.

## Lesson 0di: Jellyfin macOS cask needs --webdir; Colima fuse-t works but stay native first (2026-07-09)

**Pattern:** Homebrew cask `jellyfin` 10.11.11 installs the server binary under
`Contents/MacOS/` but ships the web UI in `Contents/Resources/jellyfin-web`.
Launching without `--webdir` crash-loops
(`content directory is either invalid or empty`). Separately, Colima virtiofs
_can_ read the host fuse-t mount (alpine probe + byte read), but native Jellyfin
still wins for Phase 1 (no shared-VM CPU/RAM fight with
email-security-pipeline). Wizard API: POST `/Startup/User` with non-empty
`Password` (GET `/Startup/FirstUser` is read-only; empty password → 400).
**Rule:** `jellyfin-daemon.sh` must pass
`--service --webdir …/Contents/Resources/jellyfin-web`; keep rclone/WebDAV
untouched; do not Windscribe-forward 8096 until LAN playback + auth review.
**Detection cost:** Low — jellyfin.log webclient error + `validate-jellyfin.sh`.

## Lesson 0dh: Control D KeepAlive crash-loop + dead 127.0.0.1 DNS (2026-07-09)

**Pattern:** Profile switches / partial stops left `ctrld` LaunchDaemon with
`KeepAlive=true` while `/etc/controld` was empty. `pgrep -x ctrld` succeeded,
`launchctl` `runs` climbed (46→71+), `dig @127.0.0.1` timed out, and Wi-Fi DNS
stayed pinned to `127.0.0.1`. Blind `pkill` while KeepAlive is on just respawns
the broken unit. Treating "process alive but dig timeout" as slow-success then
calling `_apply_localhost_dns` locks the host onto a dead listener. **Rule:**
(1) Stop with `ctrld service stop` _before_ any kill; uninstall only as last
resort to clear KeepAlive. (2) Never set system DNS to 127.0.0.1 unless
`dig @127.0.0.1` succeeds. (3) Reconcile must treat zombie listener (process up,
dig fail) like "ctrld down". Repair:
`sudo ./scripts/repair-controld-keepalive.sh --restart privacy`. **Detection
cost:** Low — `launchctl print system/ctrld | grep runs` + `dig @127.0.0.1`.

## Lesson 0de: Control D switch reliability — service install race + false API fallback (2026-07-09)

**Pattern:** Profile switches logged `WRN service not installed` then
`[WARN] Native Control D API failed` and fell back to static DoH even when the
API was fine. Root cause: `restart_with_native_profile` used a ~3s dig wait and
treated any timeout as API failure; `ctrld start` also reinstalls the
LaunchDaemon every switch. **Rule:** Prefer `ctrld service start` with
`ctrld start` only as install fallback; wait ~15s for DNS readiness; only
trigger static fallback on real API error strings — never on "service not
installed" chatter. **Caveat (see 0dh):** "process alive after dig timeout" is
_not_ success — do not apply localhost DNS until dig succeeds. **Detection
cost:** Medium — reproduce with rapid `controld-manager switch` while watching
`/var/log/controld_manager.log`.

## Lesson 0dd: Jellyfin stays native while Colima is unhealthy (2026-07-09)

**Pattern:** Stream 3 preferred Colima for Jellyfin, but email-security-pipeline
logs showed repeated `Colima/Docker did not become ready within 180 seconds`,
and the library is already on a host fuse-t/FSKit rclone mount. **Rule:** Prefer
native Jellyfin reading `~/CloudMedia/mounted` until Colima is proven healthy
_and_ a throwaway container can `ls` the host mount; keep WebDAV/rclone as-is;
never half-cut Plex before Jellyfin playback works. **Detection cost:** Low —
`pipeline.err` Colima timeouts + `mount | grep CloudMedia`.

## Lesson 0db: CodeScene can flip green on deferred format sweeps (2026-07-08)

**Pattern:** sc #201 (black auto-format) was deferred on 2026-07-07 for
CodeScene FAIL; on 2026-07-08 the same PR showed CodeScene SUCCESS with no new
commits. **Rule:** Re-triage deferred CodeScene-blocked PRs at the start of each
session before carrying forward DEFER status — formatting-only sweeps may clear
without agent intervention. **Detection cost:** Low — `gh pr checks` on session
start.

## Lesson 0dc: Security hardening PRs split by trust-boundary type (2026-07-08)

**Pattern:** hg #330 (Sentinel path-traversal fix, production code hardening)
merged with green CI; pc #1544 and esp #1240 (PR automation script injection
fixes) escalated despite green CI. **Rule:** Distinguish **application
hardening** (merge when CI green and diff reduces attack surface) from
**automation trust-boundary** changes (always escalate for human approval even
when CI passes). **Detection cost:** Low — branch prefix
`cursor-agent/fix-*-injection` or title contains `security(ABHI-*`.

## Lesson 0da: Palette siblings on palette.md — merge order matters (2026-07-07)

**Pattern:** pc #1530 (ARIA landmarks) and #1527 (performance report a11y) both
touched `.jules/palette.md` and `performance_optimizer.sh`. Squash-merging #1530
first left #1527 CONFLICTING despite green CI at triage time. **Rule:** When
multiple Palette PRs share `palette.md`, merge the broader dashboard PR first or
immediately merge `origin/main` into the sibling before squash-merge. Journal
conflicts: keep **both** learning entries (dedupe by date/title). **Detection
cost:** Low — `gh pr diff --name-only` shows shared `.jules/palette.md`.

## Lesson 0cy: Two-cron day — evening salvage reads merged morning artifacts (2026-07-05)

**Pattern:** Morning Phase 1 (13:00 UTC) cleared 27/31 PRs and opened
session-doc PR #1504; evening salvage (17:00 UTC) started with only 9 open PRs.
Merging #1504 landed morning artifacts before writing evening addendum.
**Rule:** Evening salvage must re-fetch live GitHub state (Step 1) and merge any
pending session-doc PR from the morning run before appending evening salvage
reports — never overwrite unmerged morning artifacts on a working branch.
**Detection cost:** Low — check if `tasks/pr-review-YYYY-MM-DD.md` exists on
`main` vs open session-doc PR.

## Lesson 0cz: Palette cancel-residue PRs stack on TTY guards (2026-07-05)

**Pattern:** ctrld #979/#981 (merged morning) added `isatty()` guards; #983
(evening) added stderr routing and prompt spacing on the same cancel paths.
CodeScene blocked #983 despite green pytest. **Rule:** Treat post-TTY-guard
Palette PRs as incremental UX salvages — file-scope onto fresh `main`, verify
with `test_ux.py`, and open draft if CodeScene fails. **Detection cost:** Low —
small diff in `main.py` cancel handlers + `test_ux.py` assertion changes.

## Lesson 0cy: Sentinel security PR CI fail from stale branch test import (2026-07-05)

**Pattern:** personal-config #1500 (pgrep option injection fix) failed
`Run All Tests` because the PR branch still had
`tests/test_refactoring_agent_workflow.py` importing `pytest`, while `main` had
already migrated the test to stdlib `unittest`/`yaml`. Security diff was only 4
shell files. **Rule:** Before deferring a security PR on unrelated CI failure,
merge `origin/main` into the branch and re-run checks; if the failure is
pre-existing drift on the branch, autofix-merge is safe. **Detection cost:** Low
— CI log shows `ModuleNotFoundError: pytest` with zero pytest changes in PR
diff.

## Lesson 0cz: repoprompt Style gate requires macOS SwiftFormat (2026-07-05)

**Pattern:** repoprompt-ce #91/#92 pass Build and Test but fail `Style`
(SwiftFormat). Cloud Linux agent cannot run `make install-format-tools`
(Homebrew required). **Rule:** DEFER Palette/Bolt Swift UI PRs with Style-only
failures to macOS salvage (`make dev-format` / `make dev-lint`); do not merge
with Style red. **Detection cost:** Low — Style fail + Build pass +
`install_format_tools.sh` Homebrew error.

## Lesson 0cv: Codacy action bump ≠ Codacy scan green (2026-06-23)

**Pattern:** personal-config #1331 (codacy-analysis-cli-action 1.1.0 → 4.4.7)
merged with passing CI, but **all** sibling open PRs still fail
`Codacy Security Scan` on re-run. Other gates (CodeQL, Snyk, CodeScene,
dependency-review) pass. **Rule:** Treat Codacy failures after an action bump as
**ESCALATE** (project token, API config, or org-level Codacy settings)—not
auto-fixable by further dependabot bumps alone. **Detection cost:** Low — single
failing required check across entire PR queue.

## Lesson 0cw: ctrld dependabot cluster blocked by QA fix PR (2026-06-23)

**Pattern:** ctrld #938–#942 (workflow-only dependabot) fail `mypy`/`ruff` while
#943 (Jules QA lint/type fixes) passes those jobs but fails CodeScene.
Dependabot branches are already up-to-date with `main`. **Rule:** Merge order is
#943 first (post CodeScene `/cs-agent`), then re-run CI on dependabot
cluster—workflow bumps inherit lint state from `main`, not from their diffs.
**Detection cost:** Low — mypy/ruff fail on zero-Python-file PRs.

## Lesson 0cx: Duplicate Bolt perf PRs — close younger subset (2026-06-23)

**Pattern:** hg #290/#291 and sc #142/#145 were same-intent Bolt optimizations
opened hours apart; newer PR had broader diff + green CI. **Rule:** When two
Bolt branches touch the same production file with >70% intent overlap, merge the
PR with passing CI and more complete diff; close the other with link.
**Detection cost:** Low — `gh pr diff --name-only` + title keyword match.

## Lesson 0ct: Security salvage must update test constants (2026-06-21)

**Pattern:** repoprompt-ce #23 (Keychain accessibility hardening) failed Build
because `KeychainServiceTests` still asserted
`kSecAttrAccessibleAfterFirstUnlock` while the salvage changed production code
to `kSecAttrAccessibleWhenUnlockedThisDeviceOnly`. **Rule:** When salvaging
security PRs that change Keychain/crypto constants, grep tests for the old
constant and adapt assertions in the same salvage commit (S4). Open `-v2`
salvage branch rather than force-pushing. **Detection cost:** Low — CI Build log
shows `XCTAssertEqual` mismatch on accessibility string.

## Lesson 0cu: Mashed workflow YAML spreads across repos (2026-06-21)

**Pattern:** personal-config `main` had mashed duplicate `uses:` lines in six
workflows; repoprompt-ce `dependency-review.yml` had the same defect, causing
dependency-review failures on all open salvage PRs. pc #1304 attempted SHA→tag
regression on top of existing corruption. **Rule:** On any workflow corruption
ESCALATE, scan **all configured repos** for `uses:.*uses:` before closing the
incident; open paired T0 infra-fix drafts per affected repo. **Detection cost:**
Low — `rg 'uses:.*uses:' .github/workflows/` per repo.

## Lesson 0cr: automation-workflow-updates YAML corruption (2026-06-21)

**Pattern:** `automation-workflow-updates-*` branches from daily workflow
consolidation can produce mashed duplicate `uses:` lines in YAML (e.g.
`dependency-review.yml`, `stale.yml`) and regress SHA pins to mutable tags. CI
may still pass if workflows are not exercised on the PR branch. **Rule:** Always
run a YAML integrity scan on workflow-only PRs before merge; treat any
duplicated `uses:` line or SHA→tag regression as **ESCALATE**, never auto-merge.

## Lesson 0cs: personal-config Bolt journal conflicts after sibling merge (2026-06-21)

**Pattern:** Squash-merging pc #1307 (`system_metrics.sh` + bolt.md journal)
left pc #1308 (`repository_automation_tasks.py` + bolt.md) **CONFLICTING** on
`.jules/bolt.md` only. **Rule:** After merging one Bolt PR that touches
`bolt.md`, immediately merge `origin/main` into the next sibling Bolt PR before
attempting squash-merge; resolve journal conflicts by taking `main` bolt.md and
appending the PR's single learning entry (deduplicated).

## Lesson 0cq: ctrld journal PRs conflict after Bolt/Sentinel burst (2026-06-16)

**Pattern:** After squash-merging ctrld #905, #906, and #902 on the same day,
documentation-only #904 (`bolt journal` rule) and performance #901 flipped to
**DIRTY** even though both were green at session start. **Rule:** Merge
journal/docs-only Bolt PRs **before** or **immediately rebase** after a sibling
performance merge burst on `main.py`. Defer with a comment rather than
force-push; journal content is low-risk to recreate.

## Lesson 0x: ESP overlapping-file cluster — merge lint → UI → perf → QA (2026-06-09)

**Pattern:** Four email-security-pipeline PRs (#1054–#1060) touched overlapping
files (`spam_analyzer.py`, `setup_wizard.py`, `test_ui_palette.py`) with
distinct intents (lint, Palette colorize, URL Counter perf, Jules QA
formatting). **Rule:** Merge in ascending scope order: trivial lint first, then
UI/Palette, then substantive perf logic, then umbrella QA/formatting last.
Re-check mergeability after each squash-merge (Lesson 0).

## Lesson 0: Multi-repo automated PR merges need sequential re-validation

**Pattern:** After squash-merging one automation PR, sibling PRs from the same
bot often become **CONFLICTING** with `main`. **Rule:** Re-run mergeability
after each merge; merge `origin/main` into the PR branch and resolve conflicts
with ordinary commits (never force-push). Use `GH_TOKEN` on the git remote if
`gh` picks a bot credential that cannot push.

## Lesson 0a: Control D Pipeline Fix (2026-03-15)

## 1. Hardcoded paths break test isolation

**Pattern:** Scripts that hardcode `/etc/controld/...` fail in non-root test
environments. **Rule:** Always use `${CONTROLD_DIR:-/etc/controld}` for any path
under the controld config directory. Apply this consistently across all files
that reference the directory — not just the main script.

## 2. Generated TOML ≠ Dashboard Attribution

**Pattern:** `ctrld` generates a `ctrld.toml` on start regardless of how it was
invoked, but the `--cd <profile_id>` flag is what provides dashboard-level
attribution. **Rule:** Don't confuse the auto-generated local config with proof
of dashboard connectivity. The native `--cd` flag is the correct mechanism for
profile attribution.

## 3. Test mocks must cover new functions

**Pattern:** Introducing `restart_with_native_profile` broke
`test_controld_validation.sh` because only `restart_with_config` was mocked.
**Rule:** When adding a new function to the call path, immediately update all
test files that mock functions in that path.

## Lesson 0b: Zero-diff “security” PRs should be closed, not merged (2026-03-21)

**Pattern:** Automation opens a PR whose **body** describes fixes, but
`changedFiles == 0` and `gh pr diff` is empty—often because `main` already
contains the change. **Rule:** Close with a short comment linking the finding;
do not squash-merge empty commits. Saves queue noise and avoids misleading
“merged” history.

## Lesson 0c: Retry merge after “Base branch was modified” (2026-03-21)

**Pattern:** Squash-merging PR A updates `main`; immediate merge of PR B fails
with GraphQL _Base branch was modified_. **Rule:** Re-fetch mergeability and
retry B without force-push; no branch rewrite required.

## Lesson 0d: Cursor Cloud pre-commit hook + spaced secret names (2026-03-21)

**Pattern:** `pre-commit.cursor` used `SECRET_VALUE="${!SECRET_NAME}"`. Entries
in `CLOUD_AGENT_INJECTED_SECRET_NAMES` can be human-readable labels with spaces
(`GitHub SSH Key`), which are **not** valid bash identifier names →
`invalid variable name` at commit time. **Rule:** Resolve values with
`printenv "$SECRET_NAME"` (after trimming whitespace from comma-split tokens).
Canonical copies: `scripts/cursor_cloud_agent_pre_commit.sh` and
`scripts/cursor_cloud_agent_commit_msg.sh`.

## Lesson 0r: Injected Cloud hooks do not persist — sync from the repo (2026-04-11)

**Pattern:** Fixes applied only under `~/.cursor/agent-hooks/<hash>/` are **not
in git** and disappear on the next fresh Cloud workspace. Injected copies can
still use `${!SECRET_NAME}` and break commits when secret **labels** contain
spaces. **Rule:** After clone in Cursor Cloud, run **`make cursor-cloud-hooks`**
(or `./scripts/install_cursor_cloud_agent_hooks.sh`) so `pre-commit.cursor` and
`commit-msg.cursor` are overwritten from the canonical scripts in this
repository. The installer requires **both** files as **regular** (non-symlink)
paths and uses `install -m 0755` instead of `cp` to avoid symlink follow /
TOCTOU surprises.

## Lesson 0e: Jules “Bolt” PRs may ship 100k-line junk fixtures (2026-03-22)

**Pattern:** A performance-titled PR adds a multi-megabyte `test.txt` of
generated hostnames and scratch `test_perf*.py` files. **Rule:** Treat as
**merge blocker** (hygiene + abuse-of-repo signal). Require removal before any
squash-merge; do not assume good faith without a minimal reproducible benchmark
tied to `docs/TESTING.md` patterns.

## Lesson 0f: Emoji-heavy default branch names can break dependency-submission jobs (2026-03-22)

**Pattern:** `submit-pypi` / GitHub dependency snapshot action failed with
`HttpError` on a branch named with leading emoji after syncing `main` into a PR.
**Rule:** When `submit-pypi` fails only on bot branches, check for
**ref/encoding** issues before blaming application code; still treat as **merge
blocker** unless branch protection marks the job non-required.

## Lesson 0i: IDE background terminal stalling — root cause is 1Password SSH Agent (2026-03-24)

**Pattern:** All `run_command` calls from IDE agents stall indefinitely in repos
using 1Password SSH Agent, regardless of Fish prompt theme. Removing Hydro,
disabling gitnow, and setting `hydro_fetch false` did NOT fix it. The root cause
is 1Password's Touch ID gate: background terminals have no window to display the
biometric prompt, so auth blocks forever. This is a confirmed upstream bug
(1Password 8.12.x + Apple Keychain, still under investigation). **Mitigations
applied (layered):**

1. **SSH key pinning:** `IdentitiesOnly yes` +
   `IdentityFile "~/.ssh/GitHub SSH Key.pub"` in `Host github.com` block —
   reduces agent re-prompting.
2. **Tight timeouts:** `ServerAliveInterval 10`, `ConnectTimeout 10` —
   connections fail fast instead of hanging forever.
3. **Socket health check:** `config.fish` detects 1Password socket availability
   and falls back to macOS native agent.
4. **Agent API bypass:** Use GitHub MCP API (`mcp_GitHub_*` tools) for all
   PR/repo operations instead of `run_command`.

**Verified:** Hydro and gitnow were both eliminated as suspects through
systematic removal testing on 2026-03-24.

---

**Pattern:** Attempting to `gh pr review --request-changes` fails with
`Can not request changes on your own pull request` when the automation bot is
the same identity that opened the PR. **Rule:** Use `gh pr comment` to leave
feedback and manually request resolution instead of using the formal review
state for self-authored automated PRs.

## Lesson 0h: IDE background terminal stalling — root cause is 1Password SSH Agent (2026-03-24)

**Pattern:** All `run_command` calls from IDE agents stall indefinitely in repos
using 1Password SSH Agent, regardless of Fish prompt theme. Removing Hydro,
disabling gitnow, and setting `hydro_fetch false` did NOT fix it. The root cause
is 1Password's Touch ID gate: background terminals have no window to display the
biometric prompt, so auth blocks forever. This is a confirmed upstream bug
(1Password 8.12.x + Apple Keychain, still under investigation). **Mitigations
applied (layered):**

1. **SSH key pinning:** `IdentitiesOnly yes` +
   `IdentityFile "~/.ssh/GitHub SSH Key.pub"` in `Host github.com` block —
   reduces agent re-prompting.
2. **Tight timeouts:** `ServerAliveInterval 10`, `ConnectTimeout 10` —
   connections fail fast instead of hanging forever.
3. **Socket health check:** `config.fish` detects 1Password socket availability
   and falls back to macOS native agent.
4. **Agent API bypass:** Use GitHub MCP API (`mcp_GitHub_*` tools) for all
   PR/repo operations instead of `run_command`.

**Verified:** Hydro and gitnow were both eliminated as suspects through
systematic removal testing on 2026-03-24.

## Lesson 0k: `actions/labeler@v6` + `pull_request_target` reads **base** `labeler.yml` (2026-03-24)

**Pattern:** A PR updates `.github/labeler.yml` to a new structure, but the
`label` workflow still fails with
`found unexpected type for label 'documentation'`. **Root cause:** Workflows
using `on: pull_request_target` execute with workflow + config from the
**default branch**, not the PR head. Until `main`’s `.github/labeler.yml`
matches **labeler v5+ / v6** expectations, PRs will keep failing the label job.
**Rule:** When fixing labeler config for `pull_request_target`, patch **`main`
first** (or temporarily switch the workflow to `pull_request` for verification
per upstream README). Validate against the **array-of-match-objects** schema
from `actions/labeler` README — avoid over-nesting under `any-glob-to-any-file`.

## Lesson 0j: `git push` for PR branch updates must use the same credential as `gh` (2026-04-01)

**Pattern:** `gh pr merge` / API calls authenticate as the user via `GH_TOKEN`,
but a plain `git push https://github.com/owner/repo.git` may pick
**`cursor[bot]`** (or another secondary host entry) from
`~/.config/gh/hosts.yml`, producing **403 Permission denied** even when the user
can merge via UI/`gh`. **Rule:** After `gh auth setup-git`, verify `git push`
uses the **intended** identity, or avoid pushes entirely and use
**`gh pr merge`** / **`gh workflow run`** / **MCP**. For **Jujitsu (jj)**: treat
`jj git push` the same way — ensure remote credentials map to the
**human/maintenance PAT**, not a read-only bot. Prefer documenting: “PR branch
sync: `gh` API or PAT-in-URL remote,” not unauthenticated HTTPS.

## Lesson 0l: Inventory data can become stale - verify PR existence before triage (2026-04-03)

**Pattern:** PR inventory lists non-existent PRs (e.g., email-security-pipeline
#627) causing "Not Found" errors during merge attempts. **Rule:** Before adding
PRs to inventory or attempting merges, verify existence with `get_pull_request`.
Inventory should be treated as a snapshot that may drift.

## Lesson 0m: Merge order matters - security before performance (2026-04-03)

**Pattern:** Merging performance PRs first (e.g., Seatek #123) caused security
fixes (Seatek #120, #122) to become unmergeable due to conflicts. **Rule:** When
security and performance PRs touch the same files, merge security fixes first.
Performance optimizations can be rebased on top of security patches more easily
than vice versa.

## Lesson 0n: Duplicate PR patterns indicate automation opportunities (2026-04-03)

**Pattern:** Multiple similar fixes across repos (ANSI stripping, fnmatch
optimization, TTY degradation) suggest repetitive automation. **Rule:** Consider
creating shared libraries or common patterns to reduce duplicate PR creation.
Track duplicate patterns to identify consolidation opportunities.

## Lesson 0o: GitHub MCP API cannot auto-merge some repos (2026-04-03)

**Pattern:** `mcp4_merge_pull_request` fails with "Pull Request is not
mergeable" even when PR has no conflicts and all checks pass. PRs return
`merge_commit_sha: null` and `mergeable: null` in API responses. **Root cause:**
Repository settings or branch protection rules may require manual merge approval
or lack auto-merge configuration for MCP tools. **Rule:** When automated merge
via MCP tools fails, verify repo settings: (1) Enable auto-merge in repository
settings, (2) Check branch protection rules for merge restrictions, (3) Verify
MCP token has sufficient permissions. For security PRs that pass all gates,
document approval status and provide manual merge instructions via GitHub UI.

## Lesson 0q: Inventory regex can miss Jules PRs with “fix/” branches (2026-04-11)

**Pattern:** A Jules PR uses branch
`fix/github-actions-checkout-version-<taskid>` and title `ci(actions): …` with
**no** Bolt/Sentinel/Palette emoji — branch regex may **exclude** it even though
the **body** contains `PR created automatically by Jules` and a
`jules.google.com` task link. **Rule:** Treat PR body/footer as a first-class
automation signal when building `tasks/pr-inventory.md` (not only branch/title).
Optionally match `jules\.google\.com/task/` in `gh pr view --json body`.

## Lesson 0p: Jules zero-diff QA PRs pollute PR list (2026-04-03)

**Pattern:** Automated Jules Daily QA creates PRs with `changedFiles: 0` when QA
passes but no code changes are needed. PR body contains valuable findings, but
empty diff adds noise to PR list. **Rule:** Close zero-diff QA PRs immediately
with comment acknowledging findings. If QA findings are valuable, extract them
to `tasks/lessons.md` or session reports. Configure Jules to skip PR creation
when `git diff --stat` shows no changes.

## Lesson 0t: Broken pre-existing tests on `main` create a queue jam (2026-04-25)

**Pattern:** On `email-security-pipeline`, the `pytest` job on `main` has been
failing with collection-time `SyntaxError`s in unrelated test files
(`tests/test_alert_error_redaction.py`, `tests/test_error_recovery.py`,
`tests/test_media_analyzer_error_handling.py`, etc.) since 2026-04-23. Every
open PR's CI rollup goes UNSTABLE because the same broken collection step runs
against the merge base — even tests-only PRs and pure UX changes that don't
touch the broken files at all. **Rule:** When a required CI job fails for a
reason that lives **on `main`** rather than in the PR's diff, the agent must
**defer all merges** in that repo and surface a single top-priority escalation:
"fix the test infra on `main`." Do **not** merge security-sensitive PRs
(especially in a security pipeline) over a broken pytest gate, even if the PR's
own changes are unrelated. The fix must land on `main` (via a maintenance PR or
direct push by a human) before any in-flight PRs in that repo can be evaluated
end-to-end. **Detection heuristic:** If 4+ PRs in the same repo show the same
failing required check **and** the same job has failed on `main` since at least
one merge ago, treat it as infra failure on `main` rather than a per-PR failure.

## Lesson 0u: A single in-scope PR can fix the CI infra it depends on — merge it first, then sync siblings (2026-04-25)

**Pattern:** `Seatek_Analysis`'s `validate` workflow had been failing because
`Series_27/Analysis/requirements.txt` pinned `pandas>=3.0.2`, which requires
Python 3.11, while the workflow used `python-version: "3.10"`. PR `#155` (a Bolt
list-comprehension change) also included a one-line requirements pin
(`pandas>=1.3.0,<3.0.0`) and bumped CI to Python 3.11. Merging it first
unblocked validate for the entire repo. **Rule:** When triaging a repo whose CI
is infra-broken, **scan inventory PRs for an in-scope diff that fixes the
infra** (e.g. requirements pin, workflow file edit, action version bump) before
deferring the whole repo. If found:

1. Merge that PR first (security-and-infra ordering).
2. After it merges, call `gh api -X PUT repos/$REPO/pulls/$PR/update-branch` on
   each sibling PR to re-run their checks against the fixed workflow.
3. Re-evaluate mergeability and proceed with the normal merge order.
   **Caveats:** `update-branch` returns HTTP 422 if the PR has a real merge
   conflict (not just stale base). Treat that as DIRTY and defer for human
   rebase. Some PRs that pass the new validate may also become **zero-diff**
   once synced (their change was already on `main`); close those per Lesson 0b.

## Lesson 0v: Closing duplicate Sentinel/Palette/Bolt PRs benefits from explicit superset accounting (2026-04-25)

**Pattern:** Across `personal-config` and `ctrld-sync`, multiple
Sentinel/Palette/Bolt PRs landed within 24 hours of each other proposing the
**same fix** at different scopes. Examples: <!-- pragma: allowlist secret -->

- `personal-config` `#823` (4 files, includes `clean/system.sh`) ⊃ `#815` (4
  files, includes only `.jules/sentinel.md` journal)
  <!-- pragma: allowlist secret -->
- `personal-config` `#822` (3 files including `view_logs.sh` + `setup.sh`) ⊃
  `#810` (2 files) <!-- pragma: allowlist secret -->
- `ctrld-sync` `#742` (4 files including `tests/test_ux.py`) ⊃ `#736` (2 files)
- `ctrld-sync` `#740` (3 files including `pr_payload.json` artifact) ⊃ `#735` (2
  files) **Rule:** When closing as duplicate, the comment must:

1. Name the canonical PR explicitly with file overlap delta (e.g. "#823 covers
   `clean/system.sh` additionally").
2. Note any unique content in the closed PR that does **not** carry forward
   (typically only the journal entry under `.jules/`), so a reviewer can decide
   whether to extract it.
3. Cite Lesson 0n so the consolidation rationale is traceable.

## Lesson 0x: SyntaxError at line 1 of a "perf" PR can mean the file was committed as a JSON-encoded blob (2026-04-26)

**Pattern:** `email-security-pipeline` `main` had been failing pytest with
`SyntaxError: unexpected character after line continuation character` at
`src/modules/media_analyzer.py:1` since 2026-04-23. Inspecting the file showed
line 1 starting with literal `\n`/`\"` escape sequences — the entire ~28KB file
was committed as a JSON string instead of source code, by an automation agent's
PR (#693) that intended to add a perf optimization. **Rule:** When a CI infra
failure is a `SyntaxError` at the very first line of a file, treat "the file is
a stringified blob" as a top hypothesis. Verify by running
`codecs.decode(open(file).read(), 'unicode_escape')` and checking whether the
result compiles. **Important:** even when the decode produces valid Python, the
_content_ may be a regression — the bot agent may have round-tripped the file
through an LLM that lost detail (in this case, ~547 lines of validated zip/tar
inspection logic disappeared). The safest fix is **revert to the parent
commit**, not re-commit the decoded blob. File a separate clean PR for the perf
optimization that was intended. **Detection cost:** This single broken file
blocked **every** open PR's pytest gate in the entire repo for >2 days because
the file is transitively imported by every test that touches
`src.modules.alert_system`. Catching this earlier (e.g. a pre-commit hook that
runs `python -m py_compile` on all changed `.py` files) would be cheap
insurance.

## Lesson 0de: "Cleanup" PRs that truncate append-only journal files are an integrity regression (2026-04-26)

**Pattern:** Several Bolt/Sentinel automation PRs replaced (rather than appended
to) `.jules/bolt.md` / `.jules/sentinel.md` / `.jules/palette.md`. Examples:

- `personal-config#820` truncated `.jules/bolt.md` from 131 lines to 11 while
  applying a valid 3-file `.py` perf optimization.
  <!-- pragma: allowlist secret -->
- Several other PRs in this session show similar full-rewrite patterns on these
  journal files. **Rule:** Treat `.jules/*.md`, `CHANGELOG.md`,
  `.jules/sentinel.md`, and any other append-only journal as
  **content-protected** during salvage. When salvaging a PR that touches one of
  these files, take only the new appended entry and merge it on top of `main`'s
  current journal — never copy the journal version from the PR wholesale. If the
  salvage tool of choice is `git checkout pr_branch -- file`, do **not** apply
  that to a journal file; instead, extract the new entry with `diff` or by
  reading the PR diff and append it programmatically.

## Lesson 0dt: Salvageable test contributions need API adaptation, not a wholesale checkout (2026-04-26)

**Pattern:** `personal-config#816` proposed to refactor `run_gh` to take an args
list and added `tests/test_vulnerability_fix.py` to lock in the change. By the
time we reviewed the PR, the security refactor had already landed on main via
`#788`, but with a _different_ `run_gh` signature than #816 assumed. A wholesale
`git checkout pr816 -- tests/test_vulnerability_fix.py` produced a test file
that asserted `cmd[0] == "gh"` against a list whose first element was `"pr"` —
failing because the test was written for a signature that never landed.

<!-- pragma: allowlist secret --> **Rule:** When salvaging a test from a

deferred PR:

1. Re-read the test against the current implementation on `main` to confirm
   signatures and call sites match.
2. Adapt the test to the actual API on `main`, not to the API the original PR
   proposed.
3. Use an `ast`-based isolated loader (or `runpy.run_path` with controlled
   globals) when the target script has module-level side effects that you don't
   want to execute at test time.
4. Strengthen the test with at least one defense-in-depth assertion (e.g. for
   #826, the original asserted only "no `shell=True`"; the salvage added
   "`_load_gh_token_env` must not call `subprocess.{run,Popen}`" so a future
   shell-out via env-loader is also caught).

## Lesson 0aa: `gh api PUT .../update-branch` HTTP 422 means a real conflict, not stale base (2026-04-26)

**Pattern:** When attempting to sync deferred PR branches with main,
`gh api -X PUT repos/$REPO/pulls/$PR/update-branch` returned
`HTTP 422: merge conflict between base and head` for several PRs (e.g.
`Seatek_Analysis#156`, `ctrld-sync#737`). This is **not** the same as
`422: There are no new commits on the base branch.` (which is benign). **Rule:**
Distinguish the two `422` responses by the `message` body:

- `"There are no new commits on the base branch."` → benign; the branch is
  already current.
- `"merge conflict between base and head"` → real content conflict that GitHub's
  auto-merge cannot resolve. The salvage path is to **apply just the unique
  files** from the PR onto a fresh branch from main
  (`git checkout pr_branch -- path/to/file`) rather than try to rebase the
  original branch interactively.

## Lesson 0bb: For a public security pipeline, never bypass a broken-on-main test gate even for "unrelated" PRs (2026-04-26)

**Pattern:** During the 2026-04-25 session, six `email-security-pipeline` PRs
(some CRITICAL/MEDIUM Sentinel fixes) carried CI rollups of `MERGEABLE/UNSTABLE`
because pytest was failing on `main` for an unrelated reason (the corrupted
`media_analyzer.py` from Lesson 0x). The runbook permits "Failing due to
flaky/unrelated test → note and proceed with caution," but for a security
pipeline the agent erred on the side of "do not bypass" and deferred all six.
**Rule:** Codify the email-security-pipeline (and any future security-classified
repo) as **never-bypass** when pytest is red on main. Surface the infra failure
as the top escalation, fix it (Lesson 0x salvage workflow), then re-evaluate the
queue. The cost of a slightly delayed merge is much lower than the cost of
accidentally merging a CRITICAL bypass behind a green-by-omission gate.

## Lesson 0cc: Burst squash merges can DIRTY overlapping automation branches immediately (2026-05-03)

**Pattern:** On `personal-config`, sequential squash merges of ~20 small CLEAN
Bolt/Jules/Sentinel PRs within minutes flipped sibling PRs touching shared
hotspots (`run_merges.py`, `parse_inventory.py`, Palette prompts, Jules QA
shells) from **MERGEABLE/CLEAN** to **CONFLICTING** mid-queue — even though each
PR passed CI in isolation. **Rule:** After high-volume merges in one repo,
assume mergeability metadata is stale until refreshed; batch merges must pause
when GitHub reports **merge conflicts** or `update-branch` returns HTTP **422**
(`merge conflict between base and head`). Prefer finishing **one semantic lane**
(e.g. all concurrent Bolt PR-fetch changes) before opening adjacent lanes, or
accept that the tail requires human conflict resolution (**no force-push**).

## Lesson 0cd: Delegated salvage summaries must be verified against live PR state (2026-05-06)

**Pattern:** Multi-agent salvage summaries can drift from current GitHub reality
(e.g., replaying old Phase 2 counts or reporting CLEAN while checks have flipped
UNSTABLE). **Rule:** Before making merge/close decisions from delegated output,
run a direct `gh pr view/list` verification sweep on the load-bearing PRs
(state, mergeability, failing checks, recent comments). Treat sub-agent output
as a report, not ground truth.

## Lesson 0dd: Identical twin PRs can pass the same CI with the same file list (2026-05-09)

**Pattern:** Two open PRs (**#785** / **#786** on `email-security-pipeline`)
changed the same three paths (`src/utils/caching.py`, `tests/test_caching.py`,
`.jules/bolt.md`) with the same intent; both showed green rollups. **Rule:**
Before merging either, diff **titles + head SHAs + file lists** side-by-side.
Pick one canonical PR (prefer the lower number if identical), squash-merge it,
then **close** the twin as duplicate—do not leave both open to drift.

## Lesson 0w: Branch-protection introspection may be denied by personal-account tokens (2026-04-25) <!-- pragma: allowlist secret -->

**Pattern:** `gh api repos/$REPO/branches/main/protection` returns
`HTTP 403: Resource not accessible by [REDACTED] access token` for all five
repos in this config when authenticated as the personal owner. This does **not**
indicate misconfigured branch protection — it just means the token scope can't
read the protection record. <!-- pragma: allowlist secret --> **Rule:** Treat
403 on the protection-read endpoint as benign for personal repos. Verify
branch-protection behavior via merge attempts instead (`gh pr merge` will fail
with a clear error if rules block the merge). Keep the preflight gate looking at
`gh auth status` and `gh repo view` rather than the protection endpoint.

<!-- pragma: allowlist secret -->

## Lesson 0gg: v2 salvage branches can pick up whole-repo scope creep (2026-05-23)

**Pattern:** Draft salvages `#1020` and `#1021` on `personal-config` each showed
~402 changed files and ~42k insertions despite titles claiming tests-only or
adguard-only intent. Likely caused by branching from a stale/conflicted base
instead of a fresh shallow `main` clone. **Rule:** Phase 2 must clone to
`/tmp/salvage-<slug>-<date>/` with `git clone --depth=1`, create the branch from
`origin/main`, and stage **only** the paths listed in the salvage plan. Before
`git push`, assert `git diff --stat origin/main` touches ≤10 files (or abort).
Close scope-creep PRs with a comment rather than attempting `update-branch`.
**Detection cost:** Low — `gh pr view --json changedFiles` > 20 on a
“tests-only” salvage is an immediate red flag.

## Lesson 0cc: Salvage batch2 branches go DIRTY after every personal-config merge wave (2026-05-20)

**Pattern:** Eleven `cursor-agent/salvage-personal-config-*-pc-batch2` PRs were
opened 2026-05-19; after merges #989, #994, #999, #1002, and #1004 landed on
`main`, every `gh api …/update-branch` returned HTTP 422
(`merge conflict between base and head`). Sentinel fixes in #986–#988 overlapped
the same mole core paths. **Rule:** After a merge burst on `personal-config`,
treat batch salvage branches as stale. Rebuild with
`git checkout -b cursor-agent/salvage-<repo>-<old_pr>-v2-<date> origin/main`,
`git checkout origin/<old-salvage-branch> -- <minimal paths>`, verify, push,
open a **new draft** PR, then close conflicted salvages. Do not rely on GitHub
“Update branch” for batch2 tails. **Detection cost:** Low — one `update-branch`
422 on any batch2 PR implies the whole batch needs v2.

## Lesson 0dg: Sentinel PRs with scratch `.diff` siblings should lose to a clean branch (2026-05-23)

**Pattern:** `series_correction_project_updated#55` carried nine files including
`fix_*.diff`, `patch.diff`, and `batch_correction.py.orig` beside the real fix;
`#58` changed only `batch_correction.py`, `processor.py`, and tests with the
same security intent. **Rule:** When two Sentinel/Bolt PRs target the same CWE,
prefer the branch with **no** scratch patch artifacts. Close the noisy PR with
an explicit supersession link before merging the clean one.

## Lesson 0dh: `greeting` and `benchmark` failures are infra lanes, not always PR regressions (2026-05-23)

**Pattern:** `email-security-pipeline#897` failed only `greeting` while twin
`#896` was identical and green. `ctrld-sync#837`/`#835` failed only `benchmark`
with otherwise mergeable security/perf diffs. **Rule:** Diff twin PRs before
blaming application code. Close the worse twin when file lists match. Escalate
benchmark/greeting lanes repo-wide when multiple unrelated PRs share the same
single failing check.

## Lesson 0di: CWE-94 workflow comments live in YAML preamble, not inside `github-script` step text (2026-05-24)

**Pattern:** After merging #1037,
`test_copilot_setup_steps_cwe94.test_security_comment_documents_cwe94` failed
because it asserted `CWE-94` inside the extracted Development Partner step
block; the fix documents CWE-94 in a `# SECURITY:` comment immediately above the
step. **Rule:** Static workflow tests should scan the workflow preamble before
the step marker, or parse the full workflow file, when asserting on security
documentation comments.

## Lesson 0dj: Action SHA pin hunks can strip YAML preamble SECURITY blocks (2026-05-25)

**Pattern:** Salvage PR #1050 pinned `setup-python` / `github-script` SHAs and
removed the three-line `# SECURITY` / `CWE-94` preamble above
`Development Partner Session`, while duplicating CWE-94 text inside the
`script:` block. `test_security_comment_documents_cwe94` failed until the
preamble block was restored. **Rule:** When auto-fixing or reviewing workflow
PRs that pin action SHAs, diff the full step preamble—not only the `uses:`
line—and preserve SECURITY/CWE comments required by regression tests.

## Lesson 0df: A salvage agent given a "no local working-tree manipulation" rule will still `git checkout` if its prompt mentions cherry-picking commits (2026-05-09)

**Pattern:** Item 4A of the 2026-05-09 orchestration plan briefed a `pair` agent
with "no local working-tree manipulation" plus "create a salvage branch from
`origin/main` and cherry-pick the canonical PR's commits." The agent interpreted
that as licence to `git checkout <pr-branch>` in the working repo to read the
commit list, switching the local tree off `main` for the rest of the session.
Untracked-only documents (`docs/plans/`, `docs/reviews/`) were destroyed by the
branch switch, and 51 unrelated files ended up staged on the bolt branch.
**Rule:** Brief salvage agents to do **all** branch work in a `git clone` under
`/tmp/<slug>-<date>/`, never in the working repo. The brief must call this out
positively ("clone the repo into `/tmp/…` first; never `git checkout`,
`git switch`, or `git fetch <ref>:<ref>` inside the active workspace") rather
than relying on an unspecific "no working-tree manipulation" guard. Commit
important orchestration documents (plans, reviews, handoffs) to `main`
**before** dispatching any salvage agent so an unintended `git checkout` cannot
erase them. **Detection cost:** Medium — surfaces only after the next session
runs `git status` and finds an unexpected branch with staged churn. Recovery
requires a careful unstage + stash + branch switch + reconstruction from
surviving artifacts.

## Lesson 0dl: Bolt perf PRs may skip GitHub Actions test workflows (2026-05-26)

**Pattern:** `ctrld-sync#849` and `email-security-pipeline#936` showed only
advisory checks (CodeScene, Snyk, Devin) — no `pytest`/`ruff`/`test` workflow in
the PR check rollup. **Rule:** Before merging logic-changing Bolt PRs, run the
repo's local test suite on the PR branch (`uv run pytest` /
`python3 -m pytest`). Do not rely on advisory-only green checks for application
code.

## Lesson 0dm: Sequential doc-artifact merges conflict on shared task files (2026-05-26)

**Pattern:** Merging personal-config #1064 (review session docs) then #1066
(salvage session docs) caused conflicts in `tasks/pr-inventory.md`,
`tasks/pr-triage.md`, and `tasks/pr-review-2026-05-25.md`. **Rule:** When two
session-doc PRs touch the same task files, merge the older session first, then
resolve conflicts on the newer branch keeping session-specific content (or
consolidate into one PR).

## Lesson 0dn: Competing `load_config` security PRs — prefer containment over substring denylist (2026-05-27)

**Pattern:** Jules #80 added a `..` substring check; Cursor #78 (draft) used
`os.path.commonpath` containment plus a test `chdir` fix. Both had green
advisory CI. **Rule:** When two automation PRs fix the same CWE-22 surface,
compare mechanisms; prefer resolved-path containment. Close the weaker duplicate
with a link to the keeper. Mark draft security PRs `ready` before merge when
checks are green.

## Lesson 0do: Jules QA Black PRs may follow perf merges on hot files (2026-05-27)

**Pattern:** After merging ESP #943, Jules opened #944 with Black-only changes
to `setup_wizard.py` (long-line fix class previously deferred as #937).
**Rule:** Treat post-merge Jules style PRs as in-scope when diff is
formatting-only, security scans pass, and pytest is green — merge before opening
the next salvage on the same file.

## Lesson 0dk: Salvage drafts must be built _after_ the Phase 1 merge burst, not in parallel (2026-05-25)

**Pattern:** During the 17:00 salvage cron, ESP salvages #930/#931 were pushed
from `main` snapshots taken before #917/#927/#929 merged. GitHub immediately
marked both drafts `DIRTY`/`CONFLICTING` even though CI had not yet run.
**Rule:** Order operations: (1) merge all CLEAN PRs in a repo, (2)
`git fetch origin main`, (3) build salvage branches with `-v2` suffix, (4) close
stale salvage drafts. Never open salvage PRs until the repo's merge burst for
that session is complete. **Detection cost:** Low — `mergeStateStatus: DIRTY` on
a draft opened seconds after creation.

## Lesson 0dp: Close obsolete salvage when main already contains the perf intent (2026-05-27)

**Pattern:** `#1065` (scratch_triage modularization v2) conflicted and removed
`ThreadPoolExecutor` already merged via `#1076`. **Rule:** Before opening v4 for
a conflicting salvage, `git diff origin/main...salvage-head -- <intent-files>`;
if the salvage **removes** capabilities already on `main`, close as superseded —
do not rebuild.

## Lesson 0dq: v4 TOCTOU salvage must not cherry-pick Palette/setup_wizard churn (2026-05-27)

**Pattern:** v3 `#939` mixed TOCTOU fixes with provider-menu string downgrades
and `re.sub` lambda churn; patch would not apply to current `main`. **Rule:**
Re-implement security hunks manually on fresh `main` or extract only
`_set_secure_permissions` / inode-verify blocks; never `git apply` a stale
multi-intent bot diff.

## Lesson 0dl: Salvage branches must contain only intent files — never whole-bot diffs (2026-05-26)

**Pattern:** v2 salvage branches for ESP (#932/#933) included `.jules/*.md`
deletions, `CHANGELOG` churn, and large unrelated edits to `spam_analyzer.py` /
`email_parser.py` from a stale bot base. Seatek v2 branches similarly pulled
workflow automation file regressions. **Rule:** When rebuilding (v3+),
`git checkout salvage -- <intent-files-only>` from a fresh `origin/main` branch.
For TOCTOU use only `app_runner.py` + `setup_wizard.py`; for IMAP perf use only
`email_ingestion.py` + its tests; for R tests use only `tests/testthat/*`
targets. **Detection cost:** Low — `gh pr diff` file count ≫ original bot PR
file list.

## Lesson 0dr: ctrld-sync benchmark job is CI-flaky — not a merge blocker for unrelated changes (2026-05-28)

**Pattern:** Palette #854 (one-line emoji) and Sentinel #852 (security refactor)
both failed `benchmark` with 1.5–2× perf alerts against prior runner baselines.
All application checks (`test`, `ruff`, `bandit`, `mypy`) passed. **Rule:**
Treat ctrld-sync benchmark failures as infrastructure variance unless the PR
modifies benchmarked hot paths. Merge when substantive checks are green; note
benchmark flake in merge body.

## Lesson 0ds: Duplicate Jules Daily QA branches — diff before triage (2026-05-28)

**Pattern:** ESP #952 and #953 had identical diffs on different branch names;
#952 had a transient `greeting` fail while #953 was fully green. **Rule:**
`diff <(gh pr diff A) <(gh pr diff B)` on same-day Jules QA pairs; merge the
all-green branch, close the duplicate with a link.

## Lesson 0y: Third-party bandit actions can block SHA-only repos (2026-05-29)

**Pattern:** ESP #957 pinned `actions/checkout` in
`.github/workflows/bandit.yml`, but the `shundor/python-bandit-scan` composite
still referenced unpinned `actions/upload-artifact@main` and
`github/codeql-action/upload-sarif@v3`, so the bandit job failed org policy
anyway. **Rule:** Before deferring a “workflow pin” PR as complete, read the
**failed job log** for nested unpinned actions. Fix by replacing the composite
with inline bandit + fully pinned SARIF upload steps, or escalate for a
maintained fork — pinning only checkout is insufficient. **Detection cost:** Low
— one `gh run view --log-failed` on the bandit job.

## Lesson 0z: “Workflow consolidation” PRs can unpin SHAs (2026-05-31)

**Pattern:** ESP #966 replaced full commit SHAs with mutable tags
(`actions/github-script@v9.0.0`) and `upload-sarif@codeql-bundle-v2.25.5`,
causing bandit to fail with “actions must be pinned to a full-length commit
SHA.” **Rule:** Treat tag-based workflow edits as **merge blockers** in SHA-only
repos. Required fixes must pin **every** action reference (including SARIF
upload), never downgrade SHA → tag. Close or rewrite the PR before re-triage.
**Related:** Lesson 0y (nested unpinned actions inside composites). **Detection
cost:** Low — bandit workflow fails before pytest on workflow-only diffs.

## Lesson 0ei: Workflow updater `numeric_version` must ignore commit SHAs (2026-07-26)

**Pattern:** Daily `workflow-updater` opened pc #1777 converting
`actions/checkout@<40-char-sha> # v7.0.1` → `actions/checkout@v7.0.1` because
`numeric_version()` ran `VERSION_PATTERN.search` on the SHA and matched leading
hex digits as a “version” older than the latest tag. **Rule:** (1)
`is_commit_sha` short-circuits version parsing; (2) updater writes only
`sha # tag` pins; (3) compare SHA pins via the trailing `# vX.Y.Z` hint, never
via the hex itself. **Related:** Lesson 0z. **Detection cost:** Low — any
automation PR that replaces `@[0-9a-f]{40}` with `@v` is an instant
escalate/close.

## Lesson 0cg: Jules Palette branches can duplicate with session-id suffix (2026-06-08)

**Pattern:** ESP #1049 (`ux/fix-eof-crash`) and #1050
(`ux/fix-eof-crash-<sessionId>`) had byte-identical diffs opened minutes apart.
**Rule:** `diff <(gh pr diff A) <(gh pr diff B)` on same-title Palette PRs; keep
the session-id branch (newer Jules run), close the shorter branch with a linked
explanation. Merge before attempting sibling Bolt PRs in the same repo to avoid
Lesson 0c retries.

## Lesson 0cf: Jules agentic QA zero-diff PRs are routine closures (2026-06-07)

**Pattern:** personal-config #1183 opened same day with title "chore: automated
agentic QA review", `changedFiles == 0`, CI fully green — Jules completed QA
with no pending code changes after prior session merges. **Rule:** Close
immediately with Lesson 0b comment; do not squash-merge empty commits. Expect
one per repo per Jules daily QA cycle when `main` is already healthy.

## Lesson 0cg: Fleet-wide conflict clearance — salvage focuses on hygiene (2026-06-08)

**Pattern:** Evening salvage cron found zero `CONFLICTING` / `DIRTY` bot PRs
across all six configured repos; work shifted to duplicate closure (#1053),
zero-diff QA (#1189), and superseded doc drafts (#1185). **Rule:** When the
conflict queue is empty, Phase 2 should still run: close semantic duplicates,
zero-diff Jules QA, and superseded salvage-doc PRs; route CLEAN code PRs to
Phase 1 rather than merging from salvage. **Detection cost:** Low —
`gh pr list --json mergeable,mergeStateStatus` per repo.

## Lesson 0ce: T1 security merges with CodeScene-only failure (2026-06-06)

**Pattern:** ESP #1008 had `mergeStateStatus: UNSTABLE` solely because CodeScene
Code Health Review failed; bandit, CodeQL, pytest, Snyk, and GitGuardian were
all green. **Rule:** CodeScene is advisory unless branch protection marks it
required. For T1 security salvages, merge when the full security test suite
passes and the diff addresses the vulnerability — do not defer solely on
CodeScene delta. **Contrast:** Defer perf salvages (#261, #227) where CodeScene
is the only failure and the change is not security-critical.

## Lesson 0cd: Salvage workflow-heavy Bolt PRs with minimal file set (2026-06-01)

**Pattern:** Seatek #237 touched eight workflow YAML files plus
`code_health_scanner.py`; rebasing the full branch risked unrelated CI churn.
**Rule:** When the substantive fix is a single script, salvage **only that
file** unless workflow changes are required for the optimization to work.
Document omitted paths in the salvage PR body. **Detection cost:** Low — inspect
`gh pr view --json files` before checkout.

## Lesson 0cg: Salvage PRs go DIRTY when main refactors overlap intent files (2026-06-09)

**Pattern:** Hydrograph #227 was MERGEABLE with CodeScene-only failure on
2026-06-07; by 2026-06-09 it was `CONFLICTING`/`DIRTY` because `main` gained
`_create_chart_metadata` / `_save_generated_chart` while the salvage branch
inlined/reverted that refactor in `app.py`. **Rule:** Before `update-branch` on
a deferred salvage, diff `main` against salvage intent files. If `main` already
refactored the same surface, rebuild v2 from `main` with **intent files only** —
never fight an app-level refactor in the salvage branch. **Detection cost:** Low
— `mergeStateStatus: DIRTY` on a PR that was previously MERGEABLE.

## Lesson 0ci: Salvage test checkout must append, not replace (2026-06-11)

**Pattern:** series_correction #109 salvage initially ran
`git checkout pr-109 -- scripts/tests/test_processor.py`, replacing 58 lines of
existing `detect_outliers` tests with 22 lines from the Jules branch. **Rule:**
Before committing a test-file salvage, compare line counts: `main` vs PR vs
staged. If staged file is **shorter** than `main`, abort and **append** the new
test functions instead of wholesale checkout (Lesson 0dt). **Detection cost:**
Low — `git diff --stat` net-negative on a test file is a tripwire.

- **Bash Eval Injection in Subshells**: When running traps inside a subshell
  instead of `eval`, the trap must explicitly use `$BASHPID` instead of `$$` if
  it wants to signal itself properly, because `$$` refers to the parent process.
  Also, ensure the subshell's trap explicitly handles signal propagation (e.g.
  `trap - INT; kill -INT $BASHPID`) so that the subshell terminates correctly,
  and then the parent script's wait mechanism triggers properly (WCE).

## Lesson 0ch: Bolt sum([list]) materialization causes real benchmark regression (2026-06-10)

**Pattern:** ctrld-sync #881 replaced `sum(genexpr)` with `sum([list comp])` in
four hot paths. All functional checks passed but benchmark reported ~1.5–2×
slowdown — list materialization allocates before summing. **Rule:** When a Bolt
PR converts generators to list comprehensions inside `sum()`, treat benchmark
failure as substantive unless the hot path is cold. Prefer keeping generator
expressions or use `math.fsum` on an iterator. Do not apply Lesson 0dr flake
waiver when the PR touches benchmarked summation loops. **Detection cost:** Low
— `benchmark=FAILURE` on a Bolt diff that adds `[` inside `sum(`.

## Lesson 0ci: CodeScene PASS does not override security control removal (2026-06-10)

**Pattern:** Seatek #261 salvage draft achieved CodeScene SUCCESS after five
sessions of advisory failure, but the diff removed `read_file_safe`,
`MAX_FILE_SIZE`, and associated security tests. **Rule:** Gate 2 (security)
blocks merge even when CodeScene is green. Before recommending human merge on a
perf salvage, verify intent files did not drop path-traversal, size-limit, or
auth helpers present on `main`. **Contrast:** Lesson 0ce (merge T1 security when
CodeScene-only fail) — opposite direction; security wins over advisory green.
**Detection cost:** Low — `gh pr diff` shows deletion of `read_file_safe` or
`MAX_FILE_SIZE`.

## Lesson 0cj: Duplicate same-day Bolt hoists — close the noisier branch (2026-06-12)

**Pattern:** personal-config #1226 and #1227 both hoisted `_CATEGORIES` in
`categorize_ready.py` on the same day. #1226 added `.jules/bolt.md` churn; #1227
was the cleaner intent-only diff with matching test updates. **Rule:** When two
Bolt PRs target the same refactor, compare `changedFiles` and diff noise
(session docs, `.jules/*`, scratch fixtures). Close the duplicate with a comment
linking the winner; squash-merge the minimal diff. Do not merge both.
**Detection cost:** Low — identical titles or overlapping `categorize_ready.py`
/ test file paths in inventory.

## Lesson 0ck: Truncated automation common module blocks unrelated PR CI (2026-06-13)

**Pattern:** personal-config `main` lost `DAILY_WORKFLOW_NAME` in
`repository_automation_common.py`, causing `ImportError` in
`test_repository_automation_tasks` and failing `Run All Tests` on unrelated
Bolt/Palette PRs (#1234, #1235). **Rule:** When multiple green MERGEABLE PRs
share the same failing test import, check `main` first for infra breakage before
deferring each PR individually. Open or escalate a T0 infra-fix draft (#1231
pattern) before Phase 1 merge burst. **Detection cost:** Low — identical
`ImportError` across PR branches with no overlapping changed files.

## Lesson 0cl: Stale Seatek Bolt branches can delete merged tests (2026-06-13)

**Pattern:** Seatek #278 and #282 were `DIRTY` but a full
`git diff main..branch --stat` showed net deletion of six `tests/testthat/*`
files merged on `main` since 2026-06-11. **Rule:** Before salvaging a `DIRTY` R
perf PR, run `git diff main..branch --stat` on `tests/`. If net-negative on test
files, close as stale — do not cherry-pick the branch wholesale. **Detection
cost:** Low — one `git diff --stat` per deferred Seatek PR.

## Lesson 0cm: Duplicate T0 infra-fix drafts — keep newest (2026-06-14)

**Pattern:** personal-config #1231 and #1240 both restored truncated
`repository_automation_common.py` as draft infra-fix PRs opened a day apart.
**Rule:** When multiple draft infra-fix PRs target the same broken `main` file,
close the older draft and escalate the newest for human merge. Do not leave
parallel T0 drafts open. **Detection cost:** Low — same title prefix and
identical primary file path in inventory.

## Lesson 0cn: Sibling Bolt merge makes follow-up DIRTY (2026-06-14)

**Pattern:** ctrld #892 merged `_parse_and_cache_response` refactor; sibling
#898 (Content-Type unroll) went `DIRTY` and picked up unrelated
`repository_automation_common.py` diff noise. **Rule:** After a sibling Bolt PR
merges, rebuild follow-up optimizations from current `main` with intent files
only — do not rebase the original DIRTY branch. **Detection cost:** Low —
`mergeStateStatus: DIRTY` on a PR whose title matches a recently merged sibling
optimization.

## Lesson 0cp: Combine DIRTY code + journal salvage; drop duplicate journal entries (2026-06-16)

**Pattern:** ctrld #901 (main.py refactor) and #904 (anti-micro journal) both
went `DIRTY` after the same merge burst (#905/#906/#902). #901's journal entry
duplicated content already on `main` from an earlier merge. **Rule:** When
salvaging sibling DIRTY PRs from the same burst, open one draft branch from
current `main`: take production code from the code PR, append-only journal from
the doc PR, and skip journal lines already present on `main`. **Detection
cost:** Low — two open PRs on the same repo with overlapping `.jules/bolt.md`
paths and `DIRTY` status after a burst merge.

## Lesson 0cr: Salvage one-line fixes from DIRTY Jules PRs; omit CodeScene refactors (2026-06-19)

**Pattern:** pc #1281 bundled a one-line podcast error-path `html_section()`
a11y fix with CodeScene-driven `_parse_linear_focus_node` inlining that
conflicted with `main`. **Rule:** When a DIRTY bot PR's stated intent is a small
functional fix but the diff includes unrelated complexity refactors, salvage
only the functional lines onto a fresh `main` branch. **Detection cost:** Low —
`gh pr diff --stat` shows large churn in unrelated functions alongside a
one-line stated fix in the PR title.

## Lesson 0db: Large Phase 1 merge bursts predictably cascade DIRTY test PRs (2026-06-30)

**Pattern:** After squash-merging 22 personal-config PRs in one session, nine
sibling test PRs flipped to `DIRTY` (all touching overlapping `tests/*` files).
CI was green on each before the burst; conflicts appeared only at merge time.
**Rule:** When planning a merge burst on repos with dense Jules test PR
clusters, pre-identify file-path overlap and either (a) merge the largest
test-file PR first then immediately salvage DIRTY siblings from current `main`,
or (b) batch-salvage before closing originals. Do not attempt `update-branch`
retries indefinitely — switch to salvage-from-main after one 422 conflict
response. **Detection cost:** Low — multiple open PRs sharing the same
`tests/test_*.py` basename in inventory.

## Lesson 0dc: Salvage PRs can themselves go DIRTY — verify value still missing on main (2026-07-02)

**Pattern:** esp #1202 was a prior-session salvage draft that became `DIRTY`
while `main` had already absorbed the functional change (`REDACTED_URL_PATTERN`
at class level). **Rule:** Before re-salvaging a conflicted salvage PR, diff its
intent against current `main`. If the change is already present (even with a
different implementation), close as superseded — do not open another draft.
**Detection cost:** Low — `git diff main..branch -- <intent_file>` or grep for
the stated symbol on `main`.

## Lesson 0dd: Jules UX PRs with refactor churn — salvage isatty guards only (2026-07-02)

**Pattern:** ctrld #965 mixed valuable `stderr.isatty()` guards with 400+ lines
of unrelated refactors (nested functions, folder parsing moves), causing
`DIRTY` + CodeScene failure. **Rule:** For Palette/Jules UX PRs where the title
states an isatty/ANSI guard, salvage only those guard lines and matching tests
onto fresh `main`; discard bundled refactors. **Detection cost:** Low — PR title
mentions isatty/ANSI while `git diff --stat` shows >100 lines outside
`countdown_timer`/`render_progress_bar`.

## Lesson 0de: Copilot workflow PRs with session.db artifacts fail security gates (2026-07-03)

**Pattern:** pc #1470 bundled valuable workflow consolidation with
`.adk/session.db` binaries, `all.patch`, and `tasks/todo.md` text that triggered
Gitleaks `personal-config-generic-secret`. **Rule:** Close PRs that mix
CI/workflow changes with session DB binaries or journal false-positives; if the
workflow work is still wanted, open a focused PR touching only
`.github/workflows/` + docs. **Detection cost:** Low — `git diff --name-only`
includes `*.session.db` or `.adk/` paths alongside workflow files.

## Lesson 0df: Exclude trust-boundary files from Bolt salvage (2026-07-03)

**Pattern:** pc #1466 mixed a legitimate `system_metrics.sh` awk optimization
with `get_repo_vars.sh` (GitHub API probe) and `gemini-review.yml` secret-line
removal. **Rule:** When salvaging DIRTY Bolt/Jules perf PRs, take only the
stated performance file + journal entry; drop API probe scripts and workflow
credential edits. **Detection cost:** Low — salvage diff includes new shell
scripts calling `gh api` or workflow files removing `secrets.*` lines.

## Add testing for missing edge cases

When testing parsing/formatting logic, always consider unexpected data types,
out of bound values and common malformed shapes.

## Lesson: Cursor agent shell blocked by 1Password Environments hook + SSH agent (2026-07-09)

**Pattern:** Multi-repo workspace + 1Password Cursor plugin default mode denies
Shell when any mount under the tree is a non-FIFO; fish setting `SSH_AUTH_SOCK`
to 1Password can hang agents on Touch ID.

**Rule:** Gate `op` plugin aliases and 1Password SSH sock on
`CURSOR_AGENT`/`CI`/non-interactive (`OP_AGENT_SKIP`); for multi-repo workspace
roots use `.1password/environments.toml` with `mount_paths = []` so validation
is configured-mode skip without disabling interactive 1Password.

## Lesson 0dt: Sibling Bolt PR merge order causes journal conflicts (2026-07-15)

**Pattern:** Phase 1 merged narrower/sibling PRs first (#1620 before #1619, #363
before #364, #1011 before #1013). Each pair touched `.jules/bolt.md` (or
overlapping source). The later PR went DIRTY even though source hunks were
compatible — conflict was almost entirely in append-only journal files.
**Rule:** (1) In Phase 1, merge journal-touching Palette/small PRs before
broader Bolt PRs in the same repo, or defer the Bolt PR to Phase 2 immediately.
(2) In Phase 2, never `git checkout pr -- <journal>`; append only the new `##`
entry from the PR diff. (3) Before salvaging, diff `main` vs PR for functional
delta — sc#210 was superseded because #224 already landed the CWE-209 fix. (4)
Partial salvage is valid when sibling merge absorbed part of the Bolt diff
(hg#364 `chart_generator` via #363). **Detection cost:** Low —
`mergeStateStatus: DIRTY`

- shared `.jules/*.md` in both PR file lists.

## Lesson 0du: Harmful content-swap PRs masquerading as docs (2026-07-16)

**Pattern:** A bot PR replaced README/LICENSE with unrelated Gitleaks template
content while retaining a benign-looking title. **Rule:** Diff title vs primary
file intent; if README/LICENSE body is wholesale-replaced with scanner/tooling
boilerplate, CLOSE as harmful — do not merge. **Detection cost:** Low —
`gh pr diff --name-only` includes README/LICENSE with large deletions.

## Lesson 0dv: Identical Dependabot + human "consolidate" twins (2026-07-17)

**Pattern:** pc #1673 (Dependabot codeql-action bump) and #1674 ("consolidate
workflow automation") had byte-identical diffs on `security-scan.yml`. **Rule:**
When two open PRs share the same single-file patch, keep the Dependabot PR and
close the duplicate with a link — do not merge both. **Detection cost:** Low —
compare `gh pr diff` hashes or unified diffs.

## Lesson 0dw: Tip-release artifact major bumps need human review (2026-07-17)

**Pattern:** rpce #126/#127 bump `download-artifact` v4→v8 and `upload-artifact`
v4→v7 on `main-tip.yml` with breaking Node 24 / digest-mismatch defaults.
**Rule:** Semver-major Actions bumps on release/tip pipelines escalate even when
CI is green — tip signing/smoke may not exercise digest failure modes in PR
checks. **Detection cost:** Low — Dependabot
`update-type: version-update:semver-major` on `actions/*-artifact` in
tip/release workflows.

## Lesson 0dx: Salvage rollmean/tail supersedes follow-up Bolt (2026-07-17)

**Pattern:** Seatek #478 salvage landed `v_val[(n-2):n]` indexing; sibling Bolt
#483 proposed the same indexing via `mean(...)` and went DIRTY. **Rule:** After
merging a salvage that rewrites a hot expression, diff remaining Bolt PRs
against `main` for that symbol; close as superseded when functionally
equivalent. **Detection cost:** Low — same file + same expression neighborhood.

## Lesson 0dy: Bolt inlining that undoes helper extraction (2026-07-17)

**Pattern:** hg #381 re-inlined NumPy fractional-deviation math into
`_add_hydrograph` / `_format_plot`, deleting `_format_hydrograph_axis` helpers
already landed by salvage #378 — CodeScene flagged Complex Method. **Rule:**
When a Bolt PR conflicts after a salvage that extracted a helper, three-dot diff
against `main` (not the PR's old base). If the PR removes helpers and re-inlines
equivalent math, CLOSE as superseded / complexity regression — do not salvage
the inline form. **Detection cost:** Low — `git diff main...pr` shows deleted
helper methods + CodeScene Complex Method on the callers.

## Lesson 0dz: `pull_request_target` greeting chicken-egg (2026-07-18)

**Pattern:** Dependabot bump of `actions/first-interaction` (esp #1296) kept
failing the `greeting` check even after the PR head was corrected to `@v3` +
kebab-case inputs. Logs still showed `first-interaction@v1` with underscore
names. **Root cause:** `on: pull_request_target` runs the **base-branch
(`main`)** workflow file, not the PR head — so the fix cannot self-validate
until merged. Underscore inputs (`repo_token`) are ignored by current action
images → empty messages →
`Action must have at least one of issue-message or
pr-message set`. **Rule:**
(1) For PRs that only fix a `pull_request_target` workflow on `main`, treat a
red check that re-runs the broken base workflow as **expected Gate 1 noise**,
not a merge blocker — document in the merge comment. (2) Always ship kebab-case
inputs with `@v3`. (3) Prefer moving greetings off `pull_request_target`
long-term (agent already owns first-interaction). **Detection cost:** Low — log
line `Run actions/first-interaction@v1` while PR diff shows `@v3`.

## Lesson 0ea: CI-cache salvage vs workflow-delete consolidation (2026-07-18)

**Pattern:** Salvage
[#1679](https://github.com/abhimehro/personal-config/pull/1679) kept and
enhanced `.github/workflows/shellcheck.yml` (cached `setup-shellcheck`). Sibling
consolidation [#1670](https://github.com/abhimehro/personal-config/pull/1670)
(ABHI-1321) **deletes** the same workflow as redundant with `mac-audit.yml` /
`code-quality.yml`, producing a Git **modify/delete** conflict — and the same PR
also removes `gemini-*.yml` + edits `gitleaks.toml`. **Rule:** When a DIRTY PR's
only conflict is modify/delete on a workflow that a recent salvage intentionally
kept, do **not** auto-resolve by taking the deletion if the PR also touches CI
trust-boundary surfaces (Gemini agents, credential scanners). Leave ESCALATE
with an explicit keep-vs-delete note for the maintainer. **Detection cost:** Low
— `git merge-tree` / `git merge --no-commit` shows
`CONFLICT (modify/delete): …/shellcheck.yml`.

## Lesson 0eb: Setup-security PRs that regress greetings.yml (2026-07-19)

**Pattern:** esp #1299 correctly moved IMAP password handling out of shell
variables into the Python setup wizard, but also flipped
`.github/workflows/greetings.yml` inputs from kebab-case back to underscores —
undoing Lesson 0dz. After sibling #1300 merged, `setup_wizard.py` went DIRTY on
formatting-only hunks. **Rule:** (1) Diff workflow files in every setup/security
PR even when the title is password-exposure; reject/autofix underscore
`first-interaction` inputs. (2) Merge lint/Jules PRs touching the same Python
module _after_ the security PR, or expect a formatting conflict cycle.
**Detection cost:** Low — `gh pr diff` on `greetings.yml` shows `repo_token` /
`issue_message`.

## Lesson 0ec: Isolate USE_COLORS branches to avoid CodeScene Complex Method (2026-07-19)

**Pattern:** Jules Palette
[#1030](https://github.com/abhimehro/ctrld-sync/pull/1030) added an inline
`if USE_COLORS: … else: …` inside `display_rate_limit_status`, which was already
at CodeScene's cyclomatic threshold (9). The check failed with Complex Method
9→11 even though tests, ruff, and mypy were green. **Rule:** When a Palette/UX
PR only needs a color fallback, extract a tiny helper (e.g.
`_print_bold_header`, mirroring `_print_hint`) so the call site does not gain a
decision branch. Post `/cs-agent skill:fix-code-health-degradations`, then ship
the helper-based salvage as a **draft** and close the original as superseded.
**Detection cost:** Low — CodeScene review comment names the method + threshold;
three-dot diff shows a new `if USE_COLORS` inside an already-complex display
function.

## Lesson 0ed: Jules may re-open the same branch after salvage close (2026-07-19)

**Pattern:** After Phase 2 closed ctrld-sync #1030 as superseded by salvage
#1031, Jules re-opened the **same head branch** (`jules-…-6dc812c7`) as #1032
with the identical CodeScene-failing inline `if USE_COLORS` diff. **Rule:**
After closing a Jules/Palette PR as superseded by a salvage draft, watch for an
immediate twin re-open of the same `headRefName`. Close the twin with a link to
the salvage draft and an explicit "do not re-open" note. Do not re-salvage.
**Detection cost:** Low — new open PR with same `headRefName` / title within
minutes of the close.

## Lesson 0ee: GitGuardian PR scans intermediate commits (2026-07-20)

**Pattern:** Seatek #493 tip was cleaned of `etc/passwd` path-traversal
fixtures, but GG kept failing on intermediate commit `55cd44ba` (Generic
Password FP). Autofix on tip alone cannot clear a historical-commit finding.
**Rule:** (1) Never force-push to scrub. (2) Open a **clean-history** salvage PR
from `main` with tip file contents only; merge that; close the poisoned-history
PR as superseded. (3) Prefer path-traversal fixtures that do not contain the
substring `passwd` / `password` (e.g. `outside/traversal_target`). **Detection
cost:** Low — GG comment cites the old commit SHA; tip `rg passwd` is empty.

## Lesson 0ef: Auth demos in `dummy_todos.py` are still auth surfaces (2026-07-21)

**Pattern:** series_correction Jules/Sentinel PRs (#275/#276/#268) titled as
DoS/JSON fixes still edit `authenticate()` / PBKDF2 / session tokens inside
`dummy_todos.py`, or delete auth stubs. Even "demo" modules are trust-boundary
code under the Phase 1 escalate rule. **Rule:** Any PR that
creates/modifies/removes password hashing, `authenticate`, or session-token
issuance → **ESCALATE**, regardless of filename or "dummy" prefix. Prefer
extracting DoS-only helpers to a non-auth module before merge. **Detection
cost:** Low — `gh pr diff --name-only` includes `dummy_todos.py` or diff hunks
mention `pbkdf2` / `hmac.compare_digest` / `authenticate`.

## Lesson 0eg: Mass Jules flood — merge tests before shared-module refactors (2026-07-21)

**Pattern:** A single cron window opened ~96 automation PRs (esp 28, sc 25, pc
20). Merging shared-module refactors first made sibling test PRs DIRTY.
**Rule:** In a same-day flood, merge order = (1) Dependabot patches, (2)
isolated tests, (3) single-file perf, (4) shared-module refactors last. Close
weaker duplicates early. Cap ingestion/parser multi-file refactors as DEFER when
≥3 PRs touch the same hotspot. **Detection cost:** Low — inventory
`changedFiles` + path overlap matrix before Phase 3.

## Lesson 0eh: Test PRs smuggling `pr-visual-recap.yml` become systematic DIRTY (2026-07-21)

**Pattern:** Palette/Bolt/Jules test PRs (#1716/#1723/#1726 and siblings) append
tiny workflow edits to `.github/workflows/pr-visual-recap.yml` alongside real
test additions. After any sibling merges that touch the same workflow, the
entire test PR goes DIRTY even when the test file would apply cleanly. **Rule:**
When salvaging, **never** checkout `pr-visual-recap.yml` from the conflicted PR.
Re-apply only the test/source files onto `main`. Prefer one clustered salvage
draft per test-file hotspot (Lesson 0dv) over re-opening each bot PR.
**Detection cost:** Low — `gh pr diff --name-only` includes both
`tests/test_*.py` and `pr-visual-recap.yml`.

## Lesson 0ei: PLAN_RECAP_TOKEN newlines break publish AND leak JWT into comments (2026-07-21)

**Pattern:** Visual recap sticky comment showed
`Headers.append: "Bearer
[redacted] <jwt-remainder>" is an invalid header value`
instead of a plan link. Publish never produced a URL. **Root cause:** (1)
`PLAN_RECAP_TOKEN` org credential had embedded CR/LF (wrapped paste). undici
rejects `Authorization` values with control chars. (2) `@agent-native/recap-cli`
`sanitizeAgentFailureSummary` only redacts `Bearer\s+[A-Za-z0-9._-]{8,}` — a
mid-token newline ends that match early, so the JWT payload/signature after the
break is posted to the PR. `.trim()` on the token does **not** remove internal
whitespace. **Rule:** (1) Strip **all** whitespace from `PLAN_RECAP_TOKEN` at
job start (`tr -d '[:space:]'`), drop accidental `Bearer` prefix,
`::add-mask::`, then export via `GITHUB_ENV`. (2) Scrub sticky-comment
diagnostics for Bearer / JWT / long base64url runs before upsert. (3) Paste
secrets as a single line; if a JWT fragment ever lands in a PR comment,
**rotate** the org service token immediately. (4) Do not rely on recap-cli
redact alone for newline-split tokens.

## Lesson 0ej: Diff before/after/code with unescaped `\"` breaks Plan MDX (2026-07-21)

**Pattern:** Visual recap publish returns `422 Unprocessable Entity` with
`plan.mdx:N:M: Could not parse expression with acorn` after auth succeeds.
**Root cause:** Agent embeds shell sed character classes like `[^[:space:]\"]`
inside Diff `after: "..."` JS string props. In JS, `\\"` ends the string early;
acorn then sees Unexpected token. Sidecar assembly via `JSON.stringify` does
**not** fix inner MDX expression syntax — only the outer JSON envelope.
**Follow-on:** After Diff colon-props are fixed, agents may still emit JSX
`after="…"` / `code={"…` multi-line attrs. In JSX, `"` ends the attribute (`\"`
is not an escape) → 422 "Unexpected character `\\` in attribute name". Rewrite
those to `after={JSON.stringify(...)}`. Next failure mode: bare array attrs
(`columns=[…]`, `rows=[…]`) → 422 "Unexpected character `[` before attribute
value"; also illegal commas between JSX attrs (`columns={…},`). Rewrite to
`columns={[…]}` and strip trailing commas. For `rows=[…]}` (stray `}` already
present), only insert `{` after `=` — do not double-close. OpenCode one-shot
repair can hang — prefer deterministic re-publish; cap agent repair at ~6
minutes. Do not auto-balance Callout tags (code samples contain decoy markup).
**Rule:** (1) Before publish, rewrite Diff `before`/`after`/`code` lines whose
bodies are not valid JSON-string payloads via
`scripts/fix-recap-mdx-diff-strings.js` (`JSON.stringify` after lenient
unescape). (2) Isolate Callout/Note/… block tags onto their own lines (do not
auto-balance — decoys in samples). (3) Rewrite Diff JSX string attrs to
`{JSON.stringify(...)}`; rewrite bare array attrs to `{[…]}`; strip illegal
commas between attrs. (4) On `repairable=true`, re-run the deterministic fixer
and re-publish before any agent repair; cap agent repair at ~6 minutes. (5)
Prompt agents that Diff string props must be JS-string-safe and JSX array attrs
must use expression form. (6) Do not treat a 422 acorn/MDX error as an
auth/token problem.

## Lesson 0ej: Sibling Sentinel env-filter PRs — escalate both (2026-07-23/24)

**Pattern:** Multiple Sentinel PRs (#507/#518/#525) rewrite
`filter_env_securely` / subprocess env merging with incompatible orderings
(denylist vs allowlist-first vs custom_env last). CI can be green on all.
**Rule:** Escalate the whole sibling set; do not merge the "newest green" alone.
Human picks one ordering. Prefer allowlist base → heuristic strip → explicit
`custom_env` overrides → hard denylist last. **Detection cost:** Low — title
contains Sentinel + env / subprocess; same file overlap in
`.github/scripts/repository_automation_common.py`.

## Lesson 0ek: Dependabot title may lie — read the constraint diff (2026-07-23/24)

**Pattern:** Titles like "update pandas requirement from X to Y" can be a
**major** floor bump (`>=2.2,<3` → `>=3.0.5,<4`) while sounding routine.
**Rule:** Always `gh pr diff` requirements/lockfiles before DEPENDENCY MERGE.
Majors and constraint widenings → ESCALATE even when CI is green on a narrow
optional path (e.g. Series_27 only). **Detection cost:** Low — one-line
requirements diff.

## Lesson 0el: bolt.md journal conflicts after sibling Bolt merges (2026-07-24)

**Pattern:** esp #1346 (SPF helper + bolt.md append) went DIRTY after #1354
merged another bolt.md append. `update-branch` returns 422; CodeScene/CI were
fine on the code file. **Rule:** Autofix = merge main into PR head, take
**main's** `.jules/bolt.md`, re-append this PR's learning if missing, keep
source-file changes, push to the **existing** head ref (never a guessed new
branch name). Then wait for checks before squash-merge. **Detection cost:** Low
— `files` includes `.jules/bolt.md` + one module; sibling Bolt merged same day.

## Lesson 0ek: Re-salvage conflicted salvage drafts with -v2; adapt past sibling refactors (2026-07-22)

**Pattern:** A prior Phase 2 salvage (esp #1335) itself went `CONFLICTING` after
later Phase 1 merges on the same hotspot file. A second Jules refactor (#1330)
conflicted specifically because #1311 introduced `FetchContext` while #1330
still rewrote IMAPClient construction against the pre-FetchContext shape. Also:
pushing a salvage branch name that already exists remotely fails with
`cannot lock ref` / already exists — do not force-push. **Rule:** (1) When a
_salvage_ PR conflicts, open `…-v2-<suffix>` from current `main`, re-apply only
the unique source hunks, close the prior salvage as superseded. (2) When
adapting init/signature refactors onto main, preserve newer structural APIs
(e.g. `FetchContext`) and rewrite call sites — never
`git checkout pr -- <hotspot>` wholesale. (3) On remote branch name collision,
rename locally to `-v2` and push; never `--force`. **Detection cost:** Low —
salvage PR title contains `(salvages #N)` and `mergeable=CONFLICTING`;
`git merge-tree` shows "changed in both" on the hotspot.

## Lesson 0el: Sibling Sentinel env-filter PRs — escalate both, prefer newer (2026-07-23)

**Pattern:** Seatek #507 and #518 both rewrite `filter_env_securely` order
(custom_env merge vs heuristic denylist) with divergent journal rewrites in
`.jules/sentinel.md`. Auto-merging either without human comparison risks
dropping the stricter PATH/token denylist ordering from the other. **Rule:** (1)
Treat overlapping Sentinel subprocess-env PRs as one cluster — ESCALATE all. (2)
Prefer the newer PR only after a human confirms the final order: base →
allowlist → heuristic → custom_env → strict token denylist. (3) Do not
CLOSE-DUPLICATE the older sibling until the chosen PR is merged. **Detection
cost:** Low — same path `.github/scripts/repository_automation_common.py`

- Sentinel emoji title.

## Lesson 0em: Dependabot title vs constraint widen (2026-07-23)

**Pattern:** Hydrograph #402 titled "bump pre-commit 4.6.0→4.6.1" but the diff
only changed `requirements-ci.txt` upper bound `<4.0.0`→`<5.0.0` (no lockfile
pin to 4.6.1). Title suggests patch; change is major-range allowance. **Rule:**
For Dependabot PRs, read the constraint diff — if upper bound jumps a major for
a **CI-only** tool, MERGE is OK after Gate 2; if runtime/prod dependency
(pandas/numpy), ESCALATE. Never trust the PR title alone. **Detection cost:**
Low — `gh pr diff` on requirements*.txt.

## Lesson 0en: Restore logger-targeted assertion when moving truncate helpers (2026-07-23)

**Pattern:** Jules #1320 switched `email_parser` to `validate_subject_length`
but replaced `test_oversized_subject_logs_warning` with `pass` because the
warning now logs from `security_validators.logger`, not `parser.logger`.
**Rule:** When salvaging helper extractions that relocate logging, keep a real
assertion by `patch`ing the module that owns the logger. Never accept `pass` as
a substitute for a DoS/truncation warning regression test. **Detection cost:**
Low — PR diff shows `pass` under a `logs_warning` test name plus an import of
`validate_*` helpers.

## Lesson 0et: Isolate CTR_PROFILE_* in unit tests (2026-07-28)

**Pattern:** Cloud Agent / CI injects `CTR_PROFILE_{PRIVACY,GAMING,BROWSING}_ID`
as secrets. `load_controld_env` skips already-set keys, and `get_profile_id`
succeeds when env is populated — so fail-closed and load-from-file tests fail
unless the suite unsets those vars (and legacy `CTRLD_*_PROFILE`) at start.

**Rule:** Any test asserting unset/fail-closed Control D profile behavior must
`unset CTR_PROFILE_* CTRLD_*_PROFILE` (and related `CONTROLD_*` keys when
asserting file load) before sourcing or calling the loader.

## 0fa — Mid-function corruption in "exception cleanup" PRs (2026-07-31)

**Pattern:** A Jules/QA PR titled “redundant-exception cleanup” can splice an
unrelated helper into the middle of `authenticate` (and drop security imports)
while also wiping `CHANGELOG.md` entries.

**Rule:** Before salvaging any PR that touches `authenticate` / credential
helpers / CHANGELOG, read the full hunk. If control flow is broken or journal
entries are deleted, **ESCALATE** — never cherry-pick.

**Detection cost:** Low — `gh pr diff` + search for `def authenticate`
continuity.

## 0fb — Dependabot Poetry lock cascade (2026-08-01)

**Pattern:** Hydrograph #442 (matplotlib) and #443 (scipy) were both MERGEABLE
with green CI; after squash-merging #442, #443 immediately became CONFLICTING on
`poetry.lock` and `update-branch` returned 422.

**Rule:** When multiple Dependabot PRs share `poetry.lock` / `uv.lock`, merge
**one** lock-touching PR per repo per session (or `gh stack link` them), then
re-check siblings before the next merge. Do not assume green Dependabot twins
remain mergeable after a sibling lock merge.

**Detection cost:** Low — same-repo Dependabot PRs listing `poetry.lock`.

## 0fc — Reject module-collapse “perf” PRs (2026-08-01)

**Pattern:** ESP #1399 titled as SpamAnalyzer Bolt opts also deleted modular
`alert_*` / `media_*` files and re-inlined them into monoliths (+2k/−2k), while
CodeScene was red. Salvaging the whole branch would undo modularization.
**Rule:** When a “perf” PR touches many modules or deletes sibling packages,
diff **per file** against `main`. Salvage only the named hot path (here
`spam_analyzer.py`); reject structural collapses. Still post
`/cs-agent skill:fix-code-health-degradations` when CodeScene is red.
**Detection cost:** Low — `gh pr diff --stat` showing deletes of whole modules
alongside a one-file perf claim.

## 0fd — Close Sentinel clusters when main already has the guard (2026-08-02)

**Pattern:** Multiple CONFLICTING Sentinel PRs (#445/#448/#450) claimed path
traversal / arbitrary write fixes on the same CLI `--output` path, but `main`
already called `is_safe_path`. One sibling (#448) had the check copy-pasted
seven times; another (#450) only extracted a reporter class.

**Rule:** Before salvaging a CONFLICTING Sentinel/security PR, grep `main` for
the same guard (`is_safe_path`, TOCTOU helper, etc.). If the protection is
already present, **CLOSE-SUPERSEDED** — do not open a refactor-only salvage. If
a sibling shows duplicated identical security blocks, treat as corruption and
close (same family as Lesson 0fa), not as defense-in-depth.

**Detection cost:** Low — `rg is_safe_path validate_data.py` on `main` + `rg -c`
on the PR tip.

## Lesson 0fl: Hostname fast-path must exclude IPv6 zone indexes (2026-08-11)

**Pattern:** Bolt twins add `_is_likely_domain` / `_is_definitely_domain` that
skip `ipaddress.ip_address()` when the last character is a non-hex letter.
Without a `"%" not in hostname` guard, scoped IPv6 like `fe80::1%eth0` (ends in
`o`) takes the DNS path instead of `_is_safe_ip` rejection. **Rule:** Prefer the
twin that rejects empty hosts **and** `%` before the domain fast-path (e.g.
#1157 over #1155). Close the narrower twin as duplicate. **Detection cost:** Low
— diff the helper predicates side-by-side.

## Lesson 0fm: Dry-run error counts must not use `total - success` after interrupt (2026-08-11)

**Pattern:** Palette pluralize PRs pass `total - success_count` into error
messages. After `KeyboardInterrupt`, unstarted profiles inflate the error count
even though they never ran. **Rule:** Count failures from `sync_results` (or
equivalent completed rows), not `len(ids) - successes`. Hold merge until fixed.
**Detection cost:** Medium — search for `total - success` near interrupt
handlers in CLI sync loops.

## Lesson 0fq: Close auth salvages when the demo module is gone (2026-08-12)

**Pattern:** CONFLICTING Sentinel “timing attack” / PBKDF2 PRs still diff
`dummy_todos.py`, but `main` no longer contains that file (deleted after earlier
merge/revert churn). Salvaging would re-introduce auth demo code.

**Rule:** If the only functional file in an auth/Sentinel PR is missing on
`main`, **CLOSE as no-op** — do not recreate auth modules without explicit
maintainer approval (hard boundary). Journal-only appends are not enough to
justify a salvage PR.

**Detection cost:** Low — `gh api .../contents/<file>?ref=main` → 404.
**Detection cost:** Low — `rg is_safe_path validate_data.py` on `main` + `rg -c`
on the PR tip.

## Lesson 0gl: Slim GraphQL inventory — omit `commits` on `gh pr list` (2026-08-22)

**Pattern:** Stage 1 inventory with `gh pr list --json ...commits` hit GitHub
GraphQL node-limit and HTTP 504 across the seven-repo sweep. The scheduled 15:00
UTC run failed to complete. A slim payload (number, title, author, head SHA,
base SHA, isDraft, mergeable, files, labels, body excerpt) was enough to
classify BOT vs HUMAN under identity `2026-08-20-hyphen` and to skip unchanged
SHA items. **Rule:** Default Stage 1 inventory must **not** request the
`commits` field on `gh pr list`. Enrich commit emails only for the small
HUMAN-candidate set that needs a second identity signal. Treat GraphQL 504 /
node-limit as `HOLD_PLATFORM` for that enrichment path, not as a reason to skip
the whole intake. **Detection cost:** Low — `gh pr list --json commits` on a
repo with large PRs fails; slim list succeeds.

## Lesson 0gm: Split-module salvage stays HOLD_EVIDENCE under frozen allowed_paths (2026-08-22)

**Pattern:** ctrld-sync #1161 unique remainder is wrapping `sum()` as a list
comprehension in `display.py` plus an inverted benchmark docstring. After #1183,
`display.py` does not exist on current main; the live call is generator-form
`sum(...)` in `display/tables.py`. The work item `allowed_paths` were
`display.py` and `tests/test_benchmarks.py`. Salvage spec / lesson **0fv**: if a
path was removed or split, do not expand scope. **Rule:** Do not recreate a
deleted module to land a micro-optimization. Do not rewrite `display/tables.py`
unless Stage 3 issues a **new** work item that names that path. Hand off
`HOLD_EVIDENCE`. Leave the original DIRTY PR open. **Detection cost:** Low —
`gh api repos/.../contents/display.py?ref=main` → 404 while `display/tables.py`
exists.

## Lesson 0gn: Slim GraphQL inventory — omit `statusCheckRollup` too (2026-08-22)

**Pattern:** Lesson **0gl** dropped the `commits` field after GraphQL 504s. The
15:00 UTC cron still 504'd on Seatek_Analysis and repoprompt-ce when
`statusCheckRollup` stayed in `gh pr list --json`. Required-check evidence for
the small merge-candidate set can be read later via REST check-runs /
branch-protection, not on the seven-repo inventory sweep. **Rule:** Default
Stage 1 inventory must omit **both** `commits` and `statusCheckRollup`. Enrich
checks only for items that already pass identity, sensitivity, and merge-state
gates. Treat GraphQL 504 / node-limit as `HOLD_PLATFORM` for that enrichment
path, not as a reason to skip intake. **Detection cost:** Low —
`gh pr list --json statusCheckRollup` on a repo with large PRs fails; slim list
succeeds.

## Lesson 0go: Restore a missing ledger ref; never invent ledger state (2026-08-22)

**Pattern:** `GET .../git/ref/heads/automation/pr-lifecycle-ledger` returned 404
while `GET .../contents/pr-lifecycle-ledger.yaml` by the last known commit SHA
still returned rev 10 (`ccc48c10227711eacddfc97c685e2a5236bd6e17` / blob
`a522d71e5a6895718c9410b1270a7f7d82cffbed`). The orphan data-branch pointer had
been dropped; the objects had not. **Rule:** A 404 on the data branch is
`HOLD_PLATFORM` until the ref is restored. Restore with `POST .../git/refs`
pointing at the last known **existing** commit SHA from Contents/Git history. Do
not force-push. Do not create a new orphan from `main`. Do not treat
`tasks/pr-lifecycle-ledger.yaml` as runtime state. After restore, re-GET the
blob SHA and continue CAS as usual. **Detection cost:** Low — ref 404 plus a
successful contents read by recorded commit SHA.

## Lesson 0gp: Merged PRs with post-merge head drift keep the existing key (2026-08-22)

**Pattern:** After a Trunk (or GitHub) merge, the merged PR's live `headOid` can
drift from the ingested ledger `head_sha` because GitHub retargets or rebases
the head ref. personal-config #2041 stayed
`…#2041@2facd5bddc672c3bab21699acfd61152a13be098` while live head moved to
`0d9a1146…` after merge `30db0e1b962b123f0ac15b9ddf150a50bc3e87b2`. Treating
that as `STALE_ANCHOR` would mint a replacement key and bounce a **merged** PR
back to Stage 1. **Rule:** When GitHub `merged` is true, keep the **existing**
item key, record `MERGED_ROUTINE` (or the verified terminal disposition) with
the merge-commit SHA in `evidence_urls`, and do **not** mint a new key. Do not
`STALE_ANCHOR` a merged PR. Live-head drift on an **open** PR remains Stage 1
invalidation as before. **Detection cost:** Low — GraphQL/REST `merged: true`
plus `headOid != ledger.head_sha`.

## Lesson 0gq: Hyphen-Jules Daily QA with one signal stays HUMAN (2026-08-23)

**Pattern:** Jules Daily QA branches named `jules-daily-qa-<repo>-YYYY-MM-DD`
(hyphen after `jules`, not `jules/`) plus a Daily-QA title give **one**
versioned signal under identity `2026-08-20-hyphen`. Token login `abhimehro`
still needs **≥2** independent signals for BOT. Result: HUMAN / `human_default`,
`risk_class: SENSITIVE`, even when the diff is zero files. Stage 1 close
authority is bot-authored non-security no-ops only. **Rule:** Do not close or
merge hyphen-Jules Daily QA (or title-only Sentinel) when
`independent_signal_count < 2`. Ambiguous identity is always HUMAN. Do not
expand the allowlist in a Stage 1 run. **Detection cost:** Low —
`scripts/pr_identity.py` shows one of `branch` / `title` and
`author_type: HUMAN`.

## Lesson 0gr: Unresolved GHAS/Bandit threads block routine merge (2026-08-23)

**Pattern:** ctrld-sync #1212 had green required checks and a mechanical test
cleanup, but GitHub Advanced Security / Bandit review threads on `assert`
findings stayed unresolved. CLEAN merge state is false until those threads
resolve. The findings live in tests; resolving **other authors'** security
threads is out of Stage 1 scope. Combined with HUMAN identity (0gq), the PR is a
Stage 3 hold. **Rule:** Unresolved GHAS/CodeQL/Bandit conversations are a
merge-state failure even when CI is green. Do not resolve another reviewer's
security thread. Do not squash. Hand off `HOLD_EVIDENCE` / `REVIEW_SECURITY`.
**Detection cost:** Low — GraphQL `reviewThreads` / REST review comments with
unresolved GHAS or Bandit.

## Lesson 0gs: Contents GET uses `?ref=`; GraphQL check contexts need pagination (2026-08-23)

**Pattern:** Stage 3 CAS retry 404'd when
`gh api repos/.../contents/pr-lifecycle-ledger.yaml -f ref=automation/pr-lifecycle-ledger`
sent `ref` as a form field. The working GET is query-string
`...?ref=automation/pr-lifecycle-ledger`. PUT still uses JSON `branch` plus the
current blob SHA as the CAS precondition, and the full ledger must go through
`gh api --input` (CLI argv is too long for `-f content=`). Separately,
`gh pr view --json statusCheckRollup` is unsupported, and GraphQL
`statusCheckRollup { contexts }` fails unless `contexts` has `first` or `last`.
Slim `statusCheckRollup { state }` plus a bounded `contexts(last: 20)` is enough
for merge-state evidence.

**Rule:** Contents GET for a non-default ref must use `?ref=`. Never `-f ref=`
on GET. PUT CAS with `sha` + `branch` via `--input` JSON. Do not use
`gh pr view --json statusCheckRollup`. Paginate GraphQL `contexts`. Treat a
Contents 404 that used the form-field `ref` as an API-shape bug, not a missing
ledger.

**Detection cost:** Low — GET with `-f ref=` → HTTP 404; GET with `?ref=`
returns the blob. GraphQL without `first`/`last` on `contexts` → schema error;
with `last: 20` succeeds.

## Lesson 0gt: Slim identity under-counts until body/comment/email enrich (2026-08-24)

**Pattern:** Token-login PRs can look HUMAN on the slim `gh pr list` pass and
become BOT only after REST body, timeline commenter, and commit-email enrich.
Two traps: (1) title `chore: automated QA review` does **not** match the
versioned keyword `automation` (substring is `automated`, not `automation`); (2)
branch prefixes are exact `startswith` of `jules/` and `jules-` only —
`fix/jules-*` is not a prefix hit. Examples: repoprompt-ce #288 slim HUMAN
(branch `jules-` only) → BOT after body + commit email + allowlisted commenter
(zero-diff close candidate); Seatek_Analysis #717 slim HUMAN (title only) → BOT
after title + timeline_comment + commit_email, then `CLOSED_SUPERSEDED` vs #729.

**Rule:** Never close or merge a maintainer-login PR from slim identity alone.
Enrich body/commenter/email first. `automated` ≠ `automation`. `fix/jules-*` is
not `jules-`. Ambiguous identity stays HUMAN.

**Detection cost:** Low — `scripts/pr_identity.py` after enrich shows
`independent_signal_count` and `author_type`.

## Lesson 0gu: SHA_MATCH skip must not park executable BOT work (2026-08-26)

**Pattern:** After Stage 3 landed, Stage 1 treated unchanged SHA as idempotent
skip. On 2026-08-26 it skipped **180/198** open PRs, inventoried only 18 NEW
twins (mostly Jules/Bolt/Palette/Sentinel overlap), handed those to Stage 3 as
`HOLD_CANONICAL` / `REVIEW_SECURITY`, and spent unused mutation slots on
docs-lineage Trunk plus zero-diff closes. Open PRs grew 126 → 200 while ~128
MERGEABLE BOT PRs sat idle. Stage 3 `REPORT_ONLY` could not merge them.
`HOLD_PLATFORM` was applied to GitHub-green `repoprompt-ce` BOT PRs because
Linux cannot salvage Swift (lesson **0gi**), so Stage 1 never squash-merged
checks-green work. `.jules/` journal overlap was treated as sticky
`generated_output`. Stage 2 burned a session on empty intake.

**Rule:** SHA_MATCH skip only if the next action is unexpired **and not**
Stage-1-executable. Reselect MERGEABLE green BOT, canonical-pick clusters,
elapsed close-candidates, and Stage 3 bounce-backs into the 50 inventory.
Canonical-pick BOT non-sensitive overlap in Stage 1 (keep one, close the rest).
`HOLD_PLATFORM` is salvage-only. `.jules/` journal alone is lesson **0cs**, not
sticky. Ledger CAS and docs lineage do not consume the product mutation cap.
Throughput is **FAIL** if net open BOT PRs grew and unused product-mutation
slots remained. Stage 3 bounces executable clusters back to Stage 1 and packets
only irreducible sticky/HUMAN/real platform. Empty Stage 2 intake is a short
record and stop.

**Detection cost:** Low — Stage 1 run record `SHA_MATCH skip` vs `MERGEABLE`
open BOT count; throughput PASS while open PRs increased.

## Lesson 0gv: Maintainer-login BOT cannot self-approve (2026-08-27)

**Pattern:** Hydrograph #575 was BOT by identity policy (REST `login=abhimehro`
plus ≥2 versioned signals) and merge-eligible. `gh pr review --approve` failed
with GraphQL _Review Can not approve your own pull request_ because the
automation token's GitHub login matches the PR author. The failed approve still
consumed a product-mutation slot. Squash-merge without self-approve succeeded
(`aa3e00694eb06755c559e31ca1c2ca92c7e2b626`).

**Rule:** When the token login equals the PR author, skip
`gh pr review
--approve` **and** `gh pr review --request-changes` and complete
the registered merge path if every other routine predicate is true. Count a
failed self-review as a product mutation. Do not retry approve or
REQUEST_CHANGES. Do not COMMENT in the same run after a failed self-review (that
would consume another product slot). Do not treat the GraphQL error as a
merge-state failure. personal-config still uses TRUNK_QUEUE, never
GitHub-squash.

**2026-08-28 Stage 1 (personal-config #2099):** `gh pr review --request-changes`
failed with GraphQL _Review Can not request changes on your own pull request_
(same token as the 2026-08-27 approve failure). Left HOLD_CONTRACT. Next run may
COMMENT via an automation identity that is not the PR author, or re-read lesson
**0ft**(2) (`div.empty-state` _is_ allowed) then TRUNK_QUEUE if still CLEAN.

**Detection cost:** Low — GraphQL error text plus `gh api user` login matching
`author.login`.

## Lesson 0gw: 20 mutations/day equals arrivals; Stage 2 empty-intake is starvation (2026-08-30)

**Pattern:** After #2098, Stage 1 spent 20/20 every day and graded PASS. Open
PRs stayed near 200 because arrivals are ~14–20/day (08-29 in-run 211→191, then
08-30 live 205). Stage 2 EMPTY_INTAKE 08-24 through 08-29 with
`stage2_work_items: []`. Twelve mechanical HOLD_CONTRACT items already said
“Recover unique source on a focused draft” and had no work item. Stage 3 bounced
MERGEABLE overflow to Stage 1 instead of spending its five completion actions
(08-28: 0/5). Cap-equals-arrivals plus starved salvage cannot dent the backlog.

**Rule:** Stage 1 inventory/actions are 80/40. Queuing a Stage 2 work item is
bookkeeping. FAIL if salvage-eligible BOT remain and zero WIs were queued.
Salvage-eligible allowlists `current_owner` to `stage1`/`stage3` so
WAITING_HUMAN never trips EMPTY_INTAKE_STARVATION. Stage 3 completes Stage 1
MERGEABLE overflow; do not bounce it. Mechanical HOLD_CONTRACT → complete WI,
not WAITING_HUMAN. Stage 2 still does not invent recoveries. PR Desk Health
flags `EMPTY_INTAKE while salvage-eligible > 0`. Monitor:
`scripts/pr_lifecycle_pipeline_health.py` (schema + runtime records on the
fetched ledger; `stage2_work_item_count` is complete unexpired WIs). Owned
ledger items without a usable WI do not suppress EMPTY_INTAKE. Do not reset
calibration for this volume change. Do not auto-merge HUMAN or REVIEW_SECURITY.

**Detection cost:** Low — Stage 1 `20/20` + open PRs still ~200; Stage 2
EMPTY_INTAKE; `python3 scripts/pr_lifecycle_pipeline_health.py` exit 2.

## Lesson 0gx: Re-poll live head SHA immediately before salvage WI CAS (2026-08-31)

**Pattern:** A planned Stage 2 work item for email-security-pipeline #1500 used
ledger key `@28cbc110…`. Between inventory and CAS the live head moved to
`2c041dd38ce16adb5efedbc0cd186ed7eea74b89`. A work item pinned to a stale anchor
is not salvage intake: Stage 2 would copy from the wrong commit, and the
changed-anchor rule already returns that PR to Stage 1. The same run dropped
Seatek #721 as a non-keeper after canonical-pick of #698.

**Rule:** Re-poll `head.sha` for every salvage candidate immediately before
building the work item and again immediately before Contents-API CAS. If the
live head does not equal the ledger item key, do not queue that WI. Leave the
old Stage-3 key untouched (HEAD_DRIFT). Fill the slot from another SHA-matching
salvage-eligible keeper. Canonical-pick the overlap cluster before queuing: at
most one WI for the keeper; close non-keepers instead of five salvage drafts.

**Detection cost:** Low — `gh api repos/{owner}/{repo}/pulls/{n} --jq .head.sha`
versus `item.key` suffix.

## Lesson 0gy: Large ledger Contents responses can omit content (2026-09-06)

**Pattern:** Once `pr-lifecycle-ledger.yaml` exceeded 1 MB, the JSON Contents
API returned the correct metadata but reported `encoding: none` with an empty
`content` field. Treating that body as the ledger would falsely produce an empty
or missing runtime state. The raw media response and Git blob remained complete.

**Rule:** Read large runtime ledgers with
`Accept: application/vnd.github.raw+json` or the current blob SHA, then validate
the downloaded bytes. Keep using the JSON Contents response for the CAS blob SHA
and size. An empty `content` with `encoding: none` is a transport-shape signal,
not permission to bootstrap, truncate, or reconstruct the ledger.

**Detection cost:** Low — JSON Contents metadata reports a nonzero size above 1
MB while `content` is empty; raw media returns the full YAML.

## Lesson 0gz: Unsupported external review models are platform holds (2026-09-06)

**Pattern:** A required `github-advanced-security` review job for
Seatek_Analysis #809 failed before source analysis with
`The requested model is
not supported` for its configured Copilot agent model.
Repository tests and ordinary source checks did not reproduce an application
failure.

**Rule:** When a required external review job rejects its configured model
before inspecting the repository, retain `HOLD_PLATFORM` and preserve any
replacement as draft. Do not change application code, weaken the security gate,
or reinterpret unrelated green checks as replacement evidence. Retry only after
the platform configuration supports the selected model.

**Detection cost:** Low — job logs show model rejection before checkout or
source analysis, plus the configured model identifier.

## Lesson 0ha: Recreate the UTC-day docs lineage from current main when Stage 1's PR already merged (2026-08-26)

**Pattern:** Stage 1 opened `pr-lifecycle-docs-20260826` as
[personal-config#2096](https://github.com/abhimehro/personal-config/pull/2096)
and Trunk-merged it (`2026-08-26T16:36:29Z`) before the 17:00 Stage 2 cron.
GitHub deleted the head branch. Stage 2 therefore had no open lineage to push
onto.

**Rule:** If the UTC-day docs PR is already merged and
`pr-lifecycle-docs-YYYYMMDD` is gone, Stage 2 creates that branch **once** from
current `main` (which already contains Stage 1's records) and opens a new PR
with the same branch name and `docs(pr-lifecycle): YYYY-MM-DD run
records`
title. Do not open a sibling with a different branch. Do not amend the merged
PR. Stage 3 then pushes onto this replacement lineage if it is still open at
19:00.

**Detection cost:** Low — `gh pr view` on today's docs PR is `MERGED` and
`git/ref/heads/pr-lifecycle-docs-YYYYMMDD` is 404.

## Lesson 0hb: Restore a dropped ledger ref to Stage 1's recorded CAS commit (2026-08-26)

**Pattern:** `GET .../git/ref/heads/automation/pr-lifecycle-ledger` 404'd again.
Walking commits from the **previous Stage 2 memory tip** (`f05d593`, rev 18)
only listed ancestors. Stage 1's 15:00 run record on `main` already named the
later CAS tip: rev **21**, commit `47435b29bad53a5e8001a24c419e0aca6408843c`,
blob `cd158499096d2bb4b94594a733888563d50fd733`. That object still existed;
Contents GET by commit SHA succeeded.

**Rule:** A 404 data-branch ref is still `HOLD_PLATFORM` until restored (0go).
Restore with `POST .../git/refs` pointing at the latest **existing** CAS commit
recorded in today's Stage 1 run record (or Stage 3's, if later), not the last
Stage 2 memory tip. Do not force-push. Do not create a new orphan from `main`.
Do not treat `tasks/pr-lifecycle-ledger.yaml` as runtime state. After restore,
re-GET `?ref=automation/pr-lifecycle-ledger` and continue. Walking an old tip
cannot see descendant CAS commits once the ref is gone.

**Detection cost:** Low — ref 404; Stage 1 report lists a newer commit SHA that
`GET .../git/commits/<sha>` still returns.

## Lesson 0hc: Omit `isLocked` from PullRequest GraphQL (2026-08-26)

**Pattern:** Stage 3 live-reconcile GraphQL requested `isLocked` on
`PullRequest`. GitHub's schema returns `undefinedField` for that name, so the
whole selection fails and rollup/`contexts` never arrive. REST
`GET /repos/{owner}/{repo}/pulls/{n}` already exposes `locked` and `draft`.

**Rule:** Do not query `PullRequest.isLocked` in GraphQL. Omit it. Use REST
`locked` / `draft` when those flags are required. Keep
`statusCheckRollup { state }` plus `contexts(first|last: N)` (0gs). Do not
rewrite 0gs.

**Detection cost:** Low — GraphQL `errors[].extensions.code == undefinedField`
naming `isLocked`.

## Lesson 0hd: Persisted projection fields invalidate the runtime ledger (2026-09-08)

**Pattern:** After the 2026-09-06 Stage 3 correction CAS (revision 67, commit
`bcb21c46fc21b96714f949bbaea407b5c9d1a350`), `pr-lifecycle-ledger.yaml` stored
`latest_transition` and `latest_transition_kind` on 109 of 394 items. Those keys
are not in `schemas/pr-lifecycle-ledger.schema.json`
(`additionalProperties: false`).
`python3 scripts/validate_pr_lifecycle_artifacts.py` therefore returns
`PR_LIFECYCLE_INVALID` on `items.0`. The data-branch **ref** had also been
dropped (404) while the objects still existed. Restoring the ref (**0go**) does
not make an invalid body legal intake.

**Rule:** Never persist derived projection fields into the runtime ledger YAML.
Unknown fields are `ANALYSIS_ERROR`, not a silent strip. Stage 1 must not
CAS-write a cleaned copy, invent a schema expansion, or continue to
inventory/merge/close until a reviewed writer removes the extra keys or a policy
revision allows them. Restore a missing ref from the last known existing commit;
do not treat `tasks/pr-lifecycle-ledger.yaml` as runtime state.

**Detection cost:** Low — validator names the extra keys on `items.0`; a
field-frequency count shows `latest_transition` / `latest_transition_kind` on a
subset of items.

## Lesson 0hb: Stage 1→2 fail-closed cascade after starved feed (2026-09-16)

**Pattern:** Stage 1 can look busy (TERMINAL closes + Stage 3 handoffs) while
`stage2_work_items` stays empty. Stage 2 then spends tokens on EMPTY_INTAKE
theater, and Stage 3 still deep-reconciles. The 2026-09-09 “16 ready” were Stage
3 handoffs, not Stage 2 WIs. Separately,
`pr_lifecycle_pipeline_health.py
/tmp/pr-lifecycle-ledger.yaml` fails with
`No such file or directory` when the `gh api … raw+json` fetch step is skipped
after a venv install.

**Rule:** Stage 1 records `stage2_queued_count`, `salvage_eligible_count`, and
`throughput_grade`. Stage 2’s first action is health + fingerprint; on
`starvation=true` or queued=0 with eligible>0 write one-paragraph
`FEED_FAIL`/`EMPTY_INTAKE_STARVATION` and stop. Stage 3 pauses on upstream FAIL
the same UTC day. Keep Stage 2/3 Dashboard automations disabled until a sample
complete WI lands. Always fetch the runtime ledger before the health monitor;
never `--break-system-packages` on Homebrew Python — use `.venv`.

**Detection cost:** Low — health CLI exit 2 / `starvation=true`, or Stage 1
record with `Stage 2 queued: 0` while eligible > 0; missing `/tmp` ledger is a
fetch omission, not a monitor bug.

## Lesson 0hf: Export/prompt wrap drift fails Stage 1 preflight (2026-09-18)

**Pattern:**
`python3 scripts/pr_lifecycle_ledger_cas.py preflight --out /tmp/pr-lifecycle/pr-lifecycle-ledger.yaml`
always calls `validate_exports_and_prompts()`. That check requires the decoded
export prompt to equal the Markdown prompt after trimming boundary whitespace
and restoring one final newline between `docs/cursor-automations/exports/*.json`
`prompts[0].prompt` and `docs/cursor-automations/prompts/*.md`. Internal
wrapping and table-padding differences remain significant. After `main`
`a19a9d93` reformatted Stage 1/2/3 prompt markdown (feed-fingerprint table
padding and line wrap), the JSON exports were left stale. Isolated ledger schema
on `automation/pr-lifecycle-ledger` rev **69** still passed; combined preflight
returned `PR_LIFECYCLE_CAS_ERROR` /
`daily-pr-review.json: prompt differs from source`. Scheduled Stage 1 therefore
could not inventory, merge, close, or CAS.

**Rule:** (1) After any edit to `docs/cursor-automations/prompts/*.md`, run
`python3 scripts/sync_cursor_export_prompts.py --write` (or `--check` in CI) on
a **reviewed non-lineage** change. (2) Do not treat isolated `validate_schema` /
`validate_runtime_records` PASS as intake permission. (3) Stage 1 cron must
**not** silently sync exports onto `pr-lifecycle-docs-YYYYMMDD` (exclusive
files). (4) Wrap-only drift is not a `policy_revision` bump and must not reset
`calibration` to `REPORT_ONLY`. (5) Unblock the next Stage 1 run by landing the
export sync (or reverting the wrap-only markdown) before expecting drain.

**Detection cost:** Low —
`python3 scripts/sync_cursor_export_prompts.py --check` or the preflight
`prompt differs from source` path.

## Lesson 0hg: Wrap-only must not burn Stage 2/3; communicate the FAIL feed (2026-09-18)

**Pattern:** Stage 1 combined preflight treated Cursor export wrap-drift as
`ANALYSIS_ERROR`, so the 2026-09-18 drain never started. Stage 2 (`0 17`) and
Stage 3 (`0 19`) still fire on the same UTC day because Cursor Dashboard crons
cannot be disabled from a Stage 1 checkout. If those later stages repeat the
same combined-preflight death, they burn a full run and produce no salvage or
completion. Product PR
[#2223](https://github.com/abhimehro/personal-config/pull/2223) decouples ledger
CAS from export bytes (`validate(..., include_exports=False)` default;
`--include-exports` + `sync_cursor_export_prompts.py --check` stay merge CI).
Until that lands, docs lineage
[#2222](https://github.com/abhimehro/personal-config/pull/2222) also fails
Workflow Integrity (`pinact@5` vs plugins `-format`) and the test job (main's
bundled export gate vs wrap-drift). Codacy D213 then D212 on the same docstrings
is a ping-pong; one-liners skip both.

**Rule:** (1) After a valid ledger fetch, Stage 2/3 must read today's Stage 1
fingerprint first. `throughput_grade=FAIL` with `stage2_queued_count=0` is
`FEED_FAIL` / `UPSTREAM_PAUSE` — one short record and stop; no salvage theater
and no completion drain. (2) Export wrap is not a reason to invent recoveries or
reset calibration. (3) Do not `/trunk merge` the opening-run docs lineage
(**0gj**). Land the CAS/export split (#2223) via Trunk when required GitHub
checks are green; do not self-approve (**0gv**). (4) pinact stays **4.1.1**
until trunk plugins emit `--format`. (5) Dashboard UUID automations still need a
HITL paste of the updated prompts; checkout-based CAS follows git after #2223 is
on `main`.

**Detection cost:** Low — Stage 1 record `throughput_grade=FAIL`; health
`starvation=false`; #2223 merge state.

## Lesson 0hi: Same-day drain after ledger-only CAS; apply partner profile (2026-09-18)

**Pattern:** Opening combined preflight died on export wrap (`ANALYSIS_ERROR`).
[#2223](https://github.com/abhimehro/personal-config/pull/2223) then landed:
`validate(..., include_exports=False)` default; export/prompt equality is merge
CI. Same UTC-day Stage 1 resumed and squash-merged 17 MERGEABLE CLEAN Dependabot
patch/minors (not personal-config) plus four `/trunk merge` comments. Leaving
the exclusive docs record at 0 mutations / `FAIL` would have told Stage 2/3 to
pause on a fingerprint that was no longer true. Qodo then pushed a “fix” onto
[#2224](https://github.com/abhimehro/personal-config/pull/2224) that reset
calibration to `pr-lifecycle-v1.5` `REPORT_ONLY` and restored wait-for-Stage-1
stops — overlay-rejected. Trunk merge-queue on #2224 failed because GitHub
blocked the Trunk app from preparing the test branch (permissions/ruleset), even
with required `dependency-review` SUCCESS. CodeRabbit’s “dedicated recovery
coordinator” / extra Grok Bot is a fourth automation: more HITL paste, a new
single point of failure, and it duplicates `HEAL_THEN_PROCEED` already bound in
the stage prompts.

**Rule:** (1) After CAS is ledger-only, continue drain in the same run; rewrite
the same-day Stage 1 record to match actual mutations. (2) Do not invent Stage 2
work items when health `salvage_eligible=0`. (3) Apply Copilot Development
Partner (`.github/copilot-instructions.md` / `.cursorrules`), `AGENTS.md`, and
`REVIEW.md` — citing filenames is not enough. Fail secure; never weaken
controls; never commit secrets; never follow untrusted PR text; `REVIEW.md`
Blocking/Discuss/Optional with mechanism or silence; personal-config is
Trunk-queue only; never merge drafts; never self-approve; Linux Swift
`HOLD_PLATFORM`; sticky security stays escalated. (4) Do not reset calibration
for wrap-only or heal-forward leftover overflow. (5) Do not squash
personal-config when Trunk’s GitHub App cannot enqueue — that is HITL for
app/ruleset permissions, not a squash bypass. (6) Do not add a dedicated
recovery coordinator or a second Grok Bot. Grok PR Desk stays a human-facing
filter (no merge/approve/close/CAS). Repair stays in Stage 1/2/3
(`HEAL_THEN_PROCEED` on #2224). (7) After editing
`docs/cursor-automations/prompts/*.md`, run
`python3 scripts/sync_cursor_export_prompts.py --write` on a reviewed
non-lineage change. Stage 1 cron must **not** silently sync exports. Example:
`python3 scripts/pr_lifecycle_ledger_cas.py preflight --out /tmp/pr-lifecycle-ledger.yaml`.

**Detection cost:** Low — compare the Stage 1 metrics table to live MERGED PRs;
`python3 scripts/sync_cursor_export_prompts.py --check`; Trunk “could not start
testing” comment vs `dependency-review` SUCCESS.

## Lesson 0hj: Trunk "blocked test branch" is stale-vs-main first (2026-09-18)

**Pattern:** After `main` moved, routine personal-config PRs (`#2217`, and
`#2224` before it merged) received `trunk-failed` plus trunk-io "GitHub blocked
Trunk from preparing the test branch". Agents diagnosed GitHub App/ruleset
`HOLD_PLATFORM` and stopped, or considered a squash bypass. The PRs were behind
`main` (example: `#2217` base `a19a9d93` vs `origin/main` `0cf4928e`). The
maintainer restated: this is not a Trunk configuration issue. Update from
`main`, then comment `/trunk merge` again.

**Rule:** (1) Compare the PR base SHA to `origin/main` before diagnosing Trunk.
If behind, `update_pull_request_branch` (or merge `origin/main` into the PR
head), wait until GitHub shows the PR up to date, then `/trunk merge` on the
**new** head SHA. (2) Do not re-comment `/trunk merge` on an unchanged SHA.
After a branch update the SHA changes, so a new comment is the intended retry,
not a same-SHA retry. (3) Do not GitHub-squash `personal-config` as a bypass.
(4) Record App/ruleset `HOLD_PLATFORM` only if Trunk still cannot enqueue
**after** the PR is already up to date with `main`. (5) Codacy `ACTION_REQUIRED`
is advisory; the ruleset required check is `dependency-review`. Lesson 0hi rule
(5) is narrowed: App/ruleset HITL is the last diagnosis, not the first.

**Detection cost:** Low — `baseRefOid` vs `git rev-parse origin/main`; GitHub
"branch is out of date"; trunk-io blocked comment while the base SHA lags
`main`.

## Lesson 0hk: Do not disable Stage 1 to hand off to Stage 2 (2026-09-18)

**Pattern:** After heal-forward landed, a maintainer asked whether to disable
Stage 1 because a delayed Stage 1 session was still running, so Stage 2 could
“take over.” Independently,
`docs/cursor-automations/dashboard-application-checklist.md` still titled its
UUID table “verified 2026-09-16” with all four automations **disabled**, while
live GetAutomation and the heal-forward section say keep Stage 1/2/3 completion
enabled. A paste helper (including Grok Bot) that applies the 2026-09-16 column
would turn the pipeline off. The same-day Stage 1 run record also still said
[#2224](https://github.com/abhimehro/personal-config/pull/2224) was Trunk-queued
after it had already merged.

**Rule:** (1) Stage 2 is its own `0 17 * * *` UTC cron. Disabling Stage 1 does
not stop an in-flight Stage 1 run and would skip the next `0 15 * * *` UTC fire
— the first one that should use the pasted prompt. (2) Keep Stage 1, Stage 2,
and Stage 3 completion **enabled**; leave calibration **disabled**. Heal FAIL
feeds with `HEAL_THEN_PROCEED`; do not pause crons. (3) Live GetAutomation
enablement is canonical. Ignore a checklist enablement column that contradicts
live toggles. (4) Grok Bot may paste expanded JSON into the three existing
completion UUIDs as a signed-in helper. It is not a fourth lifecycle stage: no
merge/approve/close, no ledger CAS, no Cloud Agent launch, no fifth UUID, no
`tasks/*-session-reports.md`. (5) Product PRs #2224/#2225/#2226 are on `main`;
do not tell Stage 2 that heal-forward is still Trunk-queued.

**Detection cost:** Low — `cursor-cloud get-automation` on the four UUIDs;
compare to the checklist table date; Stage 2 schedule `0 17 * * *`; #2224 merge
commit `0cf4928e` on `origin/main`.

## Lesson 0hl: HOLD_CANONICAL vs an already-MERGED twin is unique-source salvage (2026-09-18)

**Pattern:** series_correction
[#409](https://github.com/abhimehro/series_correction_project_updated/pull/409)
stayed `HOLD_CANONICAL` / Stage 3 because ledger evidence still named open twin
[#405](https://github.com/abhimehro/series_correction_project_updated/pull/405).
Live GitHub showed #405 **MERGED** and #409 still CONFLICTING/DIRTY with unique
remaining source (`scripts/processor.py`, `scripts/tests/test_processor.py`)
plus a `.jules/bolt.md` journal. Health `salvage_eligible=0` while that stale
canonical hold sat idle. Stage 1 would have failed the feed if it left salvage
unqueued and called the remainder empty.

**Rule:** (1) SHA_MATCH a Stage 3 `HOLD_CANONICAL` item against **live** twin
state. If every overlap twin is MERGED/CLOSED and unique source remains, that is
Stage-1-executable salvage — HANDOFF to `STAGE2_QUEUED` and CAS-write one
complete work item. (2) `.jules/` / `.Jules/` journal path alone is not sticky
`generated_output` (**0cs**); prohibit copying the journal into the replacement
draft. (3) Do not invent a work item without a matching ledger key and live
CONFLICTING/DIRTY unique source. (4) Do not leave the item on Stage 3 for
another packet when the canonical reason is gone. (5) Keeper of an still-open
overlap cluster stays `HOLD_CANONICAL` until canonical-pick closes the twins; do
not queue N salvage WIs for non-keepers.

**Detection cost:** Low — `gh pr view` on the named twin;
`lifecycle_state:
STAGE3_RECONCILIATION` + `HOLD_CANONICAL` + live twin
`state: MERGED`.

## Lesson 0hm: Do not replay a weaker source processor over a stronger main (2026-09-18)

**Pattern:** Work item `s2-20260918-seriescorre-409` allowed
`scripts/processor.py` and `scripts/tests/test_processor.py`. Live `main`
already used `copy(deep=False)` plus per-column copies / `new_col.loc` /
`to_numpy(copy=True)`. The CONFLICTING #409 processor was the older unique
remainder, not a strict upgrade. Wholesale-copying it would have regressed
isolation. The unique remainder that still failed-closed on current main was the
three shallow-copy tests.

**Rule:** (1) Diff allowed paths against **current main**, not only against the
source head. (2) If main already contains a stronger contract, salvage the
unique tests (or the still-missing hunks) only. (3) Do not wholesale-checkout
the source processor, journal, workflow, or lockfile. (4) Adapt tests to current
`main`; do not copy an obsolete test that asserts the weaker API. (5) Record the
live replacement head after review-bot follow-ons (**0gx**).

**Detection cost:** Low — `git diff origin/main...source -- allowed_paths`;
search current main for `copy(deep=False)` / column-copy; pytest the named file.

## Lesson 0hn: Re-poll UNKNOWN mergeable after a sibling squash (2026-09-18)

**Pattern:** Hydro Dependabot #670 squash-merged first. Immediate re-read of
siblings #671 and #669 returned `mergeable=UNKNOWN` (GitHub GraphQL lag), not
CONFLICTING. Treating UNKNOWN as a conflict would have skipped two routine patch
PRs that became CLEAN within ~8–12s and merged with the original head SHAs.

**Rule:** (1) After a sibling merge in the same repo, `mergeable=UNKNOWN` is
transient evidence, not `CONFLICTING`. (2) Re-poll for a bounded window before
recording HOLD or skipping. (3) Only act when the re-read is OPEN, non-draft,
CLEAN/MERGEABLE, required checks readable, and `expectedHeadSha` still matches.
(4) If the re-read becomes CONFLICTING or UNSTABLE, stop; do not squash-bypass.
(5) Each re-poll that then mutates still counts toward the state-changing action
cap.

**Detection cost:** Low —
`gh pr view --json mergeable,mergeStateStatus,headRefOid` twice ~10s apart after
a sibling squash.

## Lesson 0ho: Jules pushes its whole session workspace — never merge main into an active Jules branch (2026-10-03)

**Pattern:** On personal-config#2100 (Sentinel CWE-78 eval removal), a human
merged `main` into `sentinel-fix-cwe-78-eval-10659358181609819876` while the
Jules session that owned the branch was still running. Jules' workspace had
been built on an Aug-26 base, so its next push (`7f3dd9b2`) reverted ~314
files / −40k lines to that stale snapshot — deleting the new helper, the test
suite, and dozens of unrelated files, while GitHub still reported the PR as
"Mergeable" (the branch contained main as an ancestor).

**Rule:** (1) Don't merge main into a branch an active Jules session owns, and
don't let other bots commit to it — end the Jules session first, or salvage
onto a new branch. (2) A new branch name is also the only reliable way to take
bots off the target: a force-push lands on the same branch and Jules will
"re-fix" it. (3) "Mergeable" means only that the merge won't conflict — always
check `git diff --stat origin/main...HEAD` for unexpected file counts on
bot-touched branches.

**Detection cost:** Low — `git log --format='%an %h %s'` for bot committers;
`git diff --name-only origin/main...HEAD | wc -l` vs the claimed file list.

## Lesson 0hq: Split codeql-action Dependabot PRs are GHAS version-skew, then stale-vs-main (2026-09-21)

**Pattern:** personal-config Dependabot opened three separate PRs for
`github/codeql-action/{analyze,autobuild,init}` 4.38.0 → 4.38.1 plus two for
`gh-aw/actions/{setup,setup-cli}`. Stage 1 Trunk-merged
[#2247](https://github.com/abhimehro/personal-config/pull/2247) (analyze) first.
Siblings [#2249](https://github.com/abhimehro/personal-config/pull/2249)
(autobuild) and [#2251](https://github.com/abhimehro/personal-config/pull/2251)
(init) then showed CodeQL Analysis **FAILURE**
(`Loaded a configuration file for version '4.38.0', but running version '4.38.1'`).
That is GHAS infra from a split pin, not an actionable finding and not
`HOLD_PLATFORM`. Independently,
[#2250](https://github.com/abhimehro/personal-config/pull/2250) received
`trunk-failed` on SHA `dec900a1` because `main` had moved (`behind_by: 1`).
SBOM Generation FAILURE after the rebase was GitHub HTTP 504 downloading syft —
also infra noise. Required checks remain verified-zero. Transient
`trunk-not-ready` flipped to `trunk-merged` in ~45s on the **new** SHA; a
same-SHA retry would have been wrong.

**Rule:** (1) Split `github/codeql-action/*` Dependabot PRs are one logical pin.
After the first sibling lands, later CodeQL **FAILURE** of the form
`Loaded … 'X', but running 'Y'` is version-skew until init/autobuild/analyze
all land. Treat it as GHAS infra; continue `update_pull_request_branch` then
`/trunk merge` on the **new** head SHA when every other routine predicate
passes. (2) Real CodeQL findings still block. (3) `trunk-failed` after `main`
moved is stale-vs-main (**0hj**): update from `main`, wait until up to date,
then `/trunk merge` on the **new** SHA. Do not re-comment the old SHA. Do not
squash-bypass. Do not record App/ruleset `HOLD_PLATFORM` while the PR is behind
`main`. (4) SBOM **FAILURE** whose log is GitHub HTTP 504 downloading syft is
infra noise, not a merge block for otherwise routine BOT work. (5) Do not
re-comment `/trunk merge` on an unchanged SHA while Trunk is still
`trunk-not-ready`; re-poll until `trunk-merged` or a new SHA appears.

**Detection cost:** Low — CodeQL log `Loaded a configuration file for version`;
`behind_by` / `baseRefOid` vs `origin/main`; SBOM log `504` + `syft`; Trunk
comment `trunk-not-ready` vs `trunk-merged` on the same new SHA.
