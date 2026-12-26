# GitHub Actions Workflows

Canonical catalog for `.github/workflows/` (ABHI-1321 / #1469). **21 active YAML
workflows** after consolidation (includes `greetings.yml` and `pr-recap.yml`).
Prefer this table over hunting through the directory.

> **Consolidation history:** Scheduled agentic jobs live in
> `repository-automation-daily.yml` and `repository-automation-weekly.yml`.
> Removed as redundant/obsolete: standalone `shellcheck.yml` (covered by
> `mac-audit.yml`), stub `test-refactoring-agent.yml`, and the disabled Gemini
> CLI suite (`gemini-*.yml`). Companion prompts remain under
> `.github/commands/gemini-*.toml` if Gemini workflows are reintroduced.

## Catalog

### CI / quality gates

| Workflow                | Trigger                                    | Purpose                                                           |
| ----------------------- | ------------------------------------------ | ----------------------------------------------------------------- |
| `code-quality.yml`      | PR/push (shell/Python paths), dispatch     | ShellCheck + radon/ruff/bandit checks; unit tests                 |
| `security-scan.yml`     | PR/push (ignore docs), weekly, dispatch    | TruffleHog, Gitleaks, ShellCheck (error), pip-audit, CodeQL, SBOM |
| `dependency-review.yml` | PR → main                                  | GitHub Dependency Review Action on manifest changes               |
| `case-collision.yml`    | PR/push main, dispatch                     | Detect case-only filename collisions (macOS vs Linux)             |
| `mac-audit.yml`         | Paths `mac-audit/**`, weekly Mon, dispatch | ShellCheck job + macOS 15/26 audit modules                        |

### PR / issue hygiene

| Workflow              | Trigger                                                                                              | Purpose                                                                                                                                                                            |
| --------------------- | ---------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `label.yml`           | `pull_request_target`                                                                                | Auto-label PRs from changed paths                                                                                                                                                  |
| `summary.yml`         | Issue opened                                                                                         | Summarize new issues                                                                                                                                                               |
| `release-drafter.yml` | Push main + `pull_request_target`                                                                    | Maintain draft release notes                                                                                                                                                       |
| `pr-visual-recap.yml` | PR `opened` / `ready_for_review` / `reopened` / `closed` / label `visual-recap` (**not** every push) | Visual/recap sticky comment. Default agent: **OpenCode + Mistral**. Manual refresh: add label `visual-recap` or re-run from Actions. See `docs/pr-visual-recap-agent-backends.md`. |
| `pr-recap.yml`        | PR `opened` / `ready_for_review` / `closed`                                                          | Sync Linear issue state and an anchored recap via `scripts/pr_recap.py`. Dry-run when the Linear API token secret is unset.                                                        |
| `stale.yml`           | `workflow_dispatch` only                                                                             | Mark stale issues/PRs (manual; schedule removed)                                                                                                                                   |
| `main.yml`            | `workflow_dispatch`                                                                                  | Clean stale remote branches (manual)                                                                                                                                               |
| `greetings.yml`       | First-time contributor PR/issue                                                                      | Welcome message for first interaction                                                                                                                                              |

### Agent / automation

| Workflow                           | Trigger                                          | Purpose                                                                                                                                                                                                                               |
| ---------------------------------- | ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `repository-automation-daily.yml`  | Daily cron + dispatch                            | Workflow updater, perf, QA, backlog, status report                                                                                                                                                                                    |
| `repository-automation-weekly.yml` | Weekly cron + dispatch                           | Weekly retrospective (writes gated by input)                                                                                                                                                                                          |
| `gh-aw-maintenance.yml`            | `workflow_dispatch`                              | gh-aw maintenance (disable/enable/update/upgrade)                                                                                                                                                                                     |
| `jules.yml`                        | `workflow_dispatch`                              | Manual Google Jules task dispatcher; user enters a task and Jules opens a PR                                                                                                                                                          |
| `jules-pr-review.yml`              | PR opened/synchronized/reopened/ready-for-review | Automated Jules PR review with line-level comments, high-severity check failure, no auto-approval                                                                                                                                     |
| `jules-daily-qa.yml`               | `workflow_dispatch` only (UI disabled)           | **Disabled by design.** Jules only replies on Jules-initiated PRs; Actions-created Daily QA issues get no bot engagement. Daily Jules QA runs via Jules product scheduled tasks instead. Cron removed so re-enable cannot spam repos. |
| `refactoring-agent.yml`            | Issue comment `/cs-agent`                        | CodeScene PR refactoring agent                                                                                                                                                                                                        |
| `copilot-setup-steps.yml`          | PR/issues + dispatch                             | Development Partner setup comments (**CWE-94:** bind `request` via `env.REQUEST`)                                                                                                                                                     |

## Security notes

- Prefer **least privilege** `permissions:` on every workflow; do not broaden
  when editing.
- Never interpolate untrusted `github.event.*` strings into shell via `${{ }}` —
  bind through `env:` first (see `docs/AI_AGENT_SECURITY_REMEDIATION_GUIDE.md`).
- `security-scan.yml` and `dependency-review.yml` are the supply-chain/secrets
  gates; do not remove without an explicit replacement.
- Pin remote actions to full commit SHAs (keep the release tag in a comment).
  Direct tool downloads must have a checked-in publisher SHA-256 and fail before
  extraction or execution if it doesn't match. The ShellCheck and Trunk
  installers avoid Actions caches, which unpack before the installer can verify
  the release archive.
  Update the version and hashes together for every supported runner platform.
  Verify the published archives and their member names on version updates.
  The Workflow Integrity and ShellCheck Security Scan jobs exercise the real
  Trunk and ShellCheck installers on Linux.
- Give uploads explicit retention. Daily and weekly automation reports use
  14 days to cover the weekly review window; audit and security reports use 30.
- Do not hand-edit generated gh-aw lockfiles if they reappear; edit sources and
  recompile with `gh aw compile`.
- Use the maintained `gh-aw-maintenance.yml`. The differently named
  `agentics-maintenance.yml` is compiler output and is not safe to activate:
  it does not preserve the checked-in CLI checksum.
- `.github/aw/archive/` is inactive, including its generated artifact settings.
  Its Markdown sources pin GitHub MCP by OCI digest. To regenerate the
  snapshots with gh-aw v0.55.0, use
  `gh aw compile --dir .github/aw/archive --action-tag e211c855a20aa6cf9297b411466e1c382a8686db`.
  Re-audit the generated workflows before moving anything back into
  `.github/workflows/`.

## OrcaCode Review (removed — keep disabled)

Do not restore `orcarouter-code-review.yml` or rerun its historical jobs
([#2980](https://github.com/abhimehro/personal-config/issues/2980)).
Pinning the top-level action alone left its nested actions on mutable tags.
The owner should review the run history and revoke or rotate the old
`ORCAROUTER_API_KEY` if any unreviewed code could have received it.

Before changing the guard in `tests/test_workflow_supply_chain.py`, require
owner review of a replacement that:

- Runs only on an explicit owner request, never passing secrets to untrusted
  PR events or code.
- Grants only the job permissions needed for review.
- Pins the action and all transitive actions to reviewed full commit SHAs or
  uses reviewed repository-owned code instead.

## Local verification

```bash
# List workflows
ls .github/workflows/*.yml | wc -l   # expect 21

# Actionlint if installed
actionlint .github/workflows/*.yml
python3 .github/scripts/validate_workflow_pins.py .github/workflows .github/actions .github/aw/archive
python3 -m unittest tests.test_workflow_supply_chain

# Repo smoke tests (unrelated to Actions runtime, but catches YAML consumers)
make test-quick
```

## Gemini CLI workflows (removed — keep deleted)

The `gemini-*.yml` suite was removed in ABHI-1321 after a long
`disabled_manually` period. **Do not restore** unless there is a fresh, explicit
use case. Gemini CLI availability is shifting toward enterprise, and Google
Antigravity compatibility for these Actions is unproven — treat any restore as a
new design, not a rollback.

Companion prompts under `.github/commands/gemini-*.toml` are dormant reference
only. YAML history remains in git if a redesign is ever warranted.
