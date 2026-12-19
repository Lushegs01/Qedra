# 3. Change Management and Secure Development Policy

| | |
|---|---|
| Owner | **[Engineering Lead]** |
| Approved by | **[CEO]** on **[date]** |
| Version | 0.1 (draft) |
| Review | Yearly |

## Purpose

To make sure every change to QEDRA's code, infrastructure and configuration is reviewed, tested and traceable
before it reaches customers, and that security is designed in rather than added later.

## Secure development

1. **Design.** Changes to security-relevant areas (authentication, authorisation, Guard's decision path, the audit
   log, payment adapters, the sandbox, cryptography) need a short written design in the pull request: what can go
   wrong, and how the change fails closed.
2. **Coding standards.** Follow the repository's rules: no secrets in code or config files; money never as a
   floating-point number; parameterised database access only (SQLAlchemy); validate all input; no AI model on
   Guard's decision path; errors deny rather than allow.
3. **Testing.** Every change includes or updates automated tests. Security properties have tests that would fail
   if the property broke (for example `test_guard_llm_free.py`, fail-closed tests, sandbox tests).
4. **Dependencies.** Added only when needed, pinned to exact versions in the lock files, and checked for licence and
   known vulnerabilities (policy 9).
5. **AI-assisted development.** Code written with AI tools is reviewed and tested like any other code; no customer
   data or secrets are put into AI tools that are not approved under policy 6.

## Code changes

- All changes are made on a branch and merged into `main` through a **pull request**.
- **Branch protection** on `main` **[to configure in GitHub]**: pull request required, at least one approving
  review from someone other than the author (when the team has two or more engineers), all required CI checks
  passing, no force-pushes, no deletion.
- **Required checks** (`.github/workflows/ci.yml`, `deps-audit.yml`): lint (ruff), strict type checks (mypy,
  TypeScript), Python unit tests, PostgreSQL tests, dashboard and gateway tests, container builds, dependency
  vulnerability audit, secret scanning.
- Findings from automated code review are triaged before merging; security findings are fixed or recorded as a
  risk decision (policy 8).
- Commit history on `main` is never rewritten.

## Releases

- Releases are tagged `vX.Y.Z` and built by `.github/workflows/release.yml`, which re-runs the checks, verifies the
  tag matches the package versions, and publishes images with their digests (`docs/RELEASES.md`).
- Release notes list changes, especially breaking or security-relevant ones, and the image digests.

## Production changes (QEDRA-operated instances)

| Type | Examples | Process |
|---|---|---|
| Standard | Deploying a tagged release; routine OS updates | Follow the documented procedure (`docs/DEPLOY_*.md`, `docs/RELEASES.md`); take a backup first; record the change (date, version, who). |
| Normal | Configuration or infrastructure changes; policy changes on a customer's instance | Written plan with rollback; approved by a second person (or by the customer for their policies); recorded. |
| Emergency | Fixing an active incident | May proceed with the Security Lead's verbal approval; documented and reviewed within 2 working days. |

- Customer policies (PLX) are changed only at the customer's request or by the customer; AI-drafted policies take
  effect only through Guard's draft workflow, approved by a `policy_editor` other than the requester, then activated by a `policy_editor`.
- Before an upgrade: back up (`deploy/backup.sh`); after: check health endpoints and the audit chain.
- Every change can be rolled back by redeploying the previous image tag and, if needed, restoring the backup.

## Segregation of environments

Development and testing use test-mode payment credentials and demo data only. Customer data is never copied into
development or test environments.
