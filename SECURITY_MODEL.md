# Security model

## Scope

This repository manages a macOS workstation and automates pull request review
across repositories. LaunchAgents and scripts run with the maintainer's
account, and some workstation operations require administrative privileges.
The Morning Brief under `scripts/morning-brief/` ingests upstream feeds and
task data.

## Assets and trust boundaries

Protect the workstation, network and DNS settings, local files, repository
integrity, and authorization to use GitHub and local tools. Other workstation
accounts, upstream suppliers, external contributors, and untrusted agent
context are in scope where they can reach the relevant component.

## Security invariants

Use these requirements when reviewing changes.

- Workstation tasks use private temporary directories, controlled paths, and
  the minimum OS permissions they need.
- PR lifecycle automation verifies author authorization and review state
  before making changes. Merges respect repository checks and the configured
  merge queue.
- Validate URLs when Morning Brief fetches external data. Before rendering
  item links, allow only HTTP and HTTPS URLs and escape them for the HTML
  attribute context.

## GitHub Actions

GitHub Actions is a separate trust boundary. Assume contributors can control
pull request content and any comments or issue text they can submit. Authorize
the actor and verify the source revision before a job can access secrets,
write to a repository, or publish a release. Use scoped, step-local
credentials and reviewed action versions pinned to commit SHAs. Treat PR and
issue content as data when passing it to shells or AI tools.

## Security reporting

Follow the [security policy](.github/SECURITY.md) to report vulnerabilities.
