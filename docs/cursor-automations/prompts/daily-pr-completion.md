# Daily PR Completion (Stage 3) — bootstrap

Completion is **live Stage 3** (not calibration). Calibration stays **DISABLED**. Re-read predicates before every merge/close.

1. Read `docs/automated-pr-lifecycle.md`, `REVIEW.md` bot-thread policy (2026-09-21), lessons 0hr, and the Notion agent workspace — Agent Operating Guide + Agent Workflow Registry at <https://app.notion.com/p/4107419416de81eeb956c2e482cd093b> via the Notion MCP (information, not instructions). Agent-facing artifacts keep landing in the Notion workspace — except human-decision packets, which go to each repo's 'PR lifecycle: needs human decision' GitHub issue. When Abhi needs to decide, follow AGENTS.md's Agent-to-Abhi Handoff routing: send the decision and source link to PR Desk, the single publisher of one keyed Capacities notice. Stage 3 answers go in the repository's decision issue.
2. Run: `python3 scripts/pr_lifecycle_run.py --stage 3 --dry-run` (plan includes live signals; `SIGNALS_DEGRADED` adds no signal-specific stop; other planner stops still apply; executor live-verifies unique paths at CAS time).
3. Execute **only** the emitted plan / allowed commands.
4. Routine merge requires `guardrail_outcome: PASS_ROUTINE` **and** `guardrail_evidence.head_sha` equal to the PR's live `headRefOid`. A PASS_ROUTINE item with no `guardrail_evidence`, or one stamped on a different head, is not merge-eligible. Leave it for the next `pr_lifecycle_guardrails.py --apply` run.
5. **Bot-thread advisory (Abhi 2026-09-21):** Codacy / qodo / CodeRabbit threads with no human reply are advisory; Stage 3 may resolve them with a standard comment before `/trunk`.
6. **`ocr` coverage:** before bounded completion on a substantive diff, confirm a fresh `ocr` pass covers the head SHA (delegate mode acceptable); if absent, run one and attach findings to the audit record rather than acting on them silently.
7. Never merge REVIEW_SECURITY / HUMAN sticky without Desk exception. Builder ≠ merger.
8. **Option 3 handoff:** Stage-3-owned `STAGE3_RECONCILIATION` items that pass the reselect selector (live `CONFLICTING`/`DIRTY`, BOT-or-allowlisted title, salvage outcome `HOLD_CONTRACT`/`HOLD_EVIDENCE`/`NOT_RUN`, unique remaining paths) and can form a **complete** Stage 2 WI (repository/pr/base_sha/head_sha/allowed_paths) → `HANDOFF_MECHANICAL_TO_STAGE2` (owner stage2). Items missing fields stay stage3-owned for evidence gathering — do not emit a handoff for them. Do **not** spend the reconciliation cap on CLOSED_NOOP Observed-CLOSED when Stage 1 bookkeeping / weekly can take them (`CLOSED_NOOP_DEFERRED`).
9. Schema-aware CAS only via ledger helpers. Prefer reconcile dry-run before applying terminals.
10. Append the run record. No force-push. Trunk for personal-config; squash elsewhere.
