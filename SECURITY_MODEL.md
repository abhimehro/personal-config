# Threat model — Abhi's repositories (cross-repo security baseline)

Scope covers abhimehro/personal-config, ctrld-sync, email-security-pipeline, github-stats-extended, skill-execution-monitor, Seatek_Analysis, Hydrograph_Versus_Seatek_Sensors_Project, and series_correction_project_updated. The owner requested in-repository infrastructure only and identified all listed assets and attacker types as important. The owner trusts the Seatek input data files. Deployment evidence comes from Dockerfiles, Compose files, Vercel configuration, launchd plists, and GitHub workflows. Repository security policies supplied vulnerability-reporting guidance. The ctrld-sync policy also documents its SSRF allowlist.

Priorities carried over from the "Cross-Repository AI Security Baseline" profile: exploitable source-to-sink paths and fail-open controls; secret handling; CI/CD and supply chain; AI-agent/tool-injection; fail-closed allowlists.

## Components

| Component                   | Code                                                                                                                                                                                                                                                     | Trust boundary                                                                                                                                                                                                                                                              |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Workstation Automation**  | personal-config: `scripts/` (except `pr_lifecycle_*`), `configs/`, `maintenance/`, `launch-agents/`, `media-streaming/`, `network/`, `controld-system/`, `windscribe-controld/`, `macos/`, `secops/`, `lib/`                                             | Runs on the owner's Mac, often via `sudo` or KeepAlive launchd agents; touches DNS (ctrld), VPN, SSH, rclone/Alldebrid media, 1Password                                                                                                                                     |
| **PR Lifecycle Automation** | personal-config `scratch_triage.py`, `scripts/pr_lifecycle_*.py`, `scripts/pr_identity.py`, `tasks/`, `docs/automated-pr-*`, agent configs (`.agents/`, `.devin/`, `mcp-configs/`)                                                                       | Multi-repo PR review/salvage/merge pipeline acting with GitHub tokens on bot- and agent-authored PR content                                                                                                                                                                 |
| **CI/CD Workflows**         | `.github/workflows/` and `.github/scripts/` in every repo (e.g. `pr-visual-recap.yml`, `jules-*.yml`, `agentics-maintenance.yml`, `label.yml`, `greetings.yml`, `release-drafter.yml`, github-stats-extended `preview-theme.yml`, ctrld-sync `sync.yml`) | GitHub-hosted runners holding repo secrets (ANTHROPIC/OPENAI/MISTRAL keys, PLAN_RECAP_TOKEN, Control D token, GITHUB_TOKEN with write scopes); triggered by PRs/issues incl. `pull_request_target`/`issues` events                                                          |
| **DNS Sync CLI**            | ctrld-sync: `main.py`, `api_client.py`, `gh_client.py`, `sync/`, `validation.py`, `cache.py`, `config.py`                                                                                                                                                | Holds Control D API token; fetches remote blocklist JSON (allowlist: `raw.githubusercontent.com`, `github.com`, `yokoffing.github.io`; API pinned to `api.controld.com` over HTTPS) and writes rules into Control D profiles                                                |
| **Email Pipeline**          | email-security-pipeline: `src/` (`modules/email_ingestion.py`, `imap_connection.py`, `email_parser.py`, `media_*.py`, `alert_*.py`, `utils/`)                                                                                                            | Ingests attacker-controlled email + attachments over IMAP with the owner's mail credentials; sends Slack/Discord webhook alerts; runs in Docker/Colima on the Mac with `./logs`, `./data` mounted                                                                           |
| **Stats Card API**          | github-stats-extended `api/`, `src/`                                                                                                                                                                                                                     | Vercel serverless functions rendering SVG from query parameters and GitHub data, with GitHub PATs `PAT_1..n` in environment variables and `guardAccess` in `src/common/access.js`. Final scanner observations report a private repository and Vercel SSO on deployment URLs |
| **Skill Monitor Web App**   | skill-execution-monitor `server/`, `client/`, `shared/`, `drizzle/`                                                                                                                                                                                      | Express+tRPC app with OAuth login, JWT cookies, `protectedProcedure` and `adminProcedure` in `server/_core/trpc.ts`, bearer-token telemetry ingestion, Drizzle/MySQL, and a Forge-backed storage proxy. Final scanner observations report a private repository              |
| **Seatek Data Pipelines**   | Seatek_Analysis (`Updated_Seatek_Analysis.R`, `Series_27/`), Hydrograph_Versus_Seatek_Sensors_Project (`src/hydrograph_seatek_analysis/`), series_correction_project_updated (`scripts/`)                                                                | Local analysis of sensor text/Excel files into exported workbooks/charts; their CI is under CI/CD Workflows                                                                                                                                                                 |

## Entry points and who reaches them

- Skill Monitor exposes public tRPC procedures (`auth.me`, `logout`, `system.health`), OAuth callbacks, telemetry endpoints, and `/manus-storage/*`. Telemetry authentication happens after global body parsing.
- Stats Card query parameters include username, repository, gist, theme/colors, `cache_seconds`, and WakaTime `api_domain`. The scanner observed Vercel SSO restricting current deployment access. Anonymous reachability remains relevant if that protection changes.
- Any email sender: message headers, bodies, MIME parts and attachments processed by Email Pipeline.
- Anyone who can open a PR/issue/comment (outside contributors, AI bots like Jules/Copilot/Cursor/Devin): workflow triggers in CI/CD Workflows, and PR titles/bodies/diffs consumed by PR Lifecycle Automation and LLM recap/review agents (prompt-injection surface).
- Upstream sources: remote blocklists (DNS Sync CLI), npm/PyPI/uv/poetry dependencies, third-party GitHub Actions, Homebrew/curl installers in workstation scripts.
- Local: workstation scripts and launchd agents; Seatek input data files.

## Assets (owner: all of these matter)

- GitHub tokens, CI secrets and repo write access (PATs, GITHUB_TOKEN scopes, LLM API keys, PLAN_RECAP_TOKEN).
- The Mac workstation: root via sudo scripts, launchd persistence, SSH/1Password, shell dotfiles.
- Control D API token and DNS/network configuration (filtering integrity, leak prevention).
- Email account credentials and mail contents.
- Skill Monitor data and admin access (audit log, expected skill hashes, telemetry integrity).
- Seatek data integrity and exported spreadsheets.

## Attackers (owner: all matter equally)

Anonymous internet users; malicious email senders; outside PR/issue authors and AI-bot PR content reaching CI or the PR-automation agents; compromised upstream sources (blocklists, dependencies, Actions). **Exception (owner answer):** Seatek input data files are trusted — only the owner provides them — so findings that require a malicious Seatek data file are lower priority.

## Existing controls (observed)

- ctrld-sync: SSRF host allowlist + HTTPS pin, path-traversal and bidi-character sanitization, retry with jitter.
- email-security-pipeline: `create_secure_ssl_context()` for IMAP, webhook-token redaction in logs, CRLF/CSV-formula sanitization.
- github-stats-extended: whitelist/blacklist `guardAccess`, Vercel 10s/128MB limits.
- skill-execution-monitor: OAuth state nonce cookie (CSRF), timing-safe bearer compare, zod input schemas, admin/owner procedures.
- CI: `pr-visual-recap.yml` uses plain `pull_request` (no fork secrets); Trunk/Bandit/dependency-review; sensitive-path holds on autonomous merges in the PR lifecycle.
- Seatek repos: path-traversal checks, defusedxml, formula-injection neutralization on export.

## Security Invariants

These rules describe required protections. Gaps recorded here come from inspected code and scanner findings. Owner statements above determine accepted risk and priority changes.

- **Authentication and authorization (CWE-306, CWE-862, CWE-639).** Skill Monitor uses `sdk.authenticateRequest` and the tRPC `protectedProcedure` and `adminProcedure` gates for protected operations. Object access also checks the caller's entitlement to the key or record. `hasValidTelemetryBearer` verifies the ingest token before accepting telemetry. The storage proxy in `server/_core/storageProxy.ts` currently signs caller-selected keys without a login or ownership gate. CI workflows authorize the commenter's repository permission before giving an agent write tokens. Several `refactoring-agent.yml` workflows lack this check. `scratch_triage.py` also lacks author authorization before administrative merges.
- **Command injection and agent input (CWE-78).** Branch names, PR content, issue text, and model output remain data throughout workflow execution. Shell commands pass untrusted values as quoted arguments through environment variables. The pinned CodeScene action in four critical reports interpolates the PR head ref into its shell script. Agent privileges and secret access require authorization independent of instructions found in a comment or repository file. The ctrld-sync `summary.yml` workflow currently lets issue text influence a bot-authored comment.
- **Database injection (CWE-89).** Skill Monitor database operations preserve Drizzle's structured query and value-binding interfaces in `server/db.ts`, including `eq` and value objects. Any raw SQL escape hatch requires explicit parameter binding. Schema validation supplements query binding.
- **SSRF and egress (CWE-918).** ctrld-sync blocklist downloads stay within its configured HTTPS host allowlist, and Control D API requests stay pinned to `api.controld.com`. Redirect destinations obey the same boundary. The Stats Card WakaTime fetcher requires a destination policy for `api_domain` and a separately encoded username. The scanner reports that callers can currently select arbitrary HTTPS hostnames and ports.
- **HTML/SVG injection (CWE-79).** Stats Card validates the gradient angle in `isValidGradient` and finite numeric values for `border_radius` before `Card.renderGradient` or `Card.render` writes SVG attributes. The scanner found gaps in both paths and the error renderer. Morning Brief applies URL-scheme validation and attribute escaping to RSS and Linear links. Its existing `html.escape` treatment of titles does not cover those links.
- **CSRF and sessions (CWE-352, CWE-347).** Skill Monitor OAuth callbacks retain nonce-cookie state verification in `server/_core/oauth.ts`. Session handling retains signature verification through `jose.jwtVerify` in `server/_core/sdk.ts`, with a strong deployment JWT secret. Cookie-authenticated mutations require origin/CSRF protection appropriate to their browser entry points. The telemetry bearer token remains independently required.
- **Files and exports (CWE-22, CWE-377, CWE-1236).** Seatek path containment, defusedxml use, and spreadsheet formula neutralization remain enforced at file/export boundaries. Workstation jobs create private temporary paths with `mktemp` before writing or reading diagnostic logs. The fixed paths in `secops/phase3-qa-health.sh` currently permit a second local account to pre-place files or symlinks. Skill Monitor development file serving preserves Vite's host and filesystem deny rules. `setupVite` currently replaces those configured rules.
- **Secrets and cryptography (CWE-200, CWE-319).** Email IMAP retains `create_secure_ssl_context()` and certificate verification. Alert logging preserves webhook redaction helpers. GitHub PATs, Control D tokens, email credentials, OAuth/JWT keys, and AI provider keys remain confined to authorized processes and steps. Writing long-lived AI keys to `GITHUB_ENV` broadens exposure to subsequent workflow steps. Telemetry uses the existing length check and `timingSafeEqual` comparison.
- **Resource bounds (CWE-400, CWE-770, CWE-1333).** Email parsing bounds decoded headers before regex matching and carries nesting depth and a cumulative byte budget through archive recursion. `_process_tar_member` currently resets the depth passed to `_handle_nested_tar_member`. `EMAIL_ADDRESS_PATTERN` receives an unbounded decoded From header. Skill Monitor limits request bodies before expensive parsing and bounds dev-log requests. Its global 50 MB parsers currently run before authentication, and its dev log sink buffers some bodies without a cap.
- **Release and supply-chain integrity (CWE-829).** Privileged workflows execute reviewed code and use trusted release targets. PR head SHAs do not become release targets solely because a fork PR fired an event. Release Drafter workflows in personal-config, email-security-pipeline, and ctrld-sync currently accept that input. Action SHA pinning fixes the selected version but still requires review of that version's handling of attacker-controlled input.

## Evidence and deployment assumptions

Owner-provided facts are the asset priorities, attacker priorities, trusted Seatek inputs, infrastructure scope, and requested tag kinds. Code observations and scanner deployment observations supply architecture and reachability context. They do not independently justify changing scanner severity.

The completed seven-repository scan reports public access to the affected Seatek, email, ctrld-sync, and personal-config PR surfaces. Its Stats Card findings report a private repository and deployment redirects to Vercel SSO. The completed Skill Monitor scan reports a private repository and a read/triage collaborator attack path for its refactoring workflow. These observations describe the scanned environment and resolve the earlier public-access assumption for Stats Card.

Evidence includes ctrld-sync `SECURITY.md`, Skill Monitor authentication and database modules, and the completed findings in scans `scan-6cb22fd963a6491ab25e1d52b299b128` and `scan-017fd4f7b23e42c5a380ff688e469f95`.

## Out of scope / accepted risk (owner)

- Findings that require a malicious Seatek input data file may be lowered because the owner supplies those files. CI workflows in Seatek repositories retain the outside-contributor threat boundary.

## Open questions

- Is the Stats Card API instance whitelisted to the owner's username only, and which PAT scopes does it hold?
- Is Skill Monitor single-user (owner only) or are other OAuth users allowed?
