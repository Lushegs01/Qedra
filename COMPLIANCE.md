# COMPLIANCE

**QEDRA is not certified** under any standard (SOC 2, ISO 27001, PCI DSS or otherwise). This document maps QEDRA's
controls to common audit expectations so that customers can use them as evidence in their own programmes. The
security review checklist behind it is docs/SECURITY_REVIEW.md, including the items still open. Company policy
templates mapped to SOC 2 and ISO 27001 are in docs/policies/, and the buyer-facing summary is
docs/SECURITY_OVERVIEW.md.

| Expectation | QEDRA control | Status |
|---|---|---|
| Change management | All changes via reviewed commits; CI gates (lint, strict typing, tests) on every PR | M0: CI defined |
| Supply chain | Dependencies locked (`uv.lock`), base images pinned by digest, CI actions pinned by SHA | M0 |
| Isolation of untrusted input | Docker sandbox (see SECURITY.md) | M0 |
| Access control (policy editing, approvals) | Guard: separate agent and approver tokens per principal, maker-checker per action, AND of required roles (M3/M7). Dashboard: per-person sign-in, roles viewer/scanner/policy_editor/approver/auditor checked server-side, each approver acting with their own Guard token (M13). Policies are activated either by changing the Guard config (the customer's own change management) or, for LLM-drafted policies, only through the gateway by a `policy_editor` who did not request the draft, with every step audit-logged (M11) | M13: done (SSO via OpenID Connect and TOTP two-factor added in Session 30) |
| Logging and audit trail | Hash-chained append-only decision log with tamper detection (M3). Exports in JSON or CSV carry every hashed field, so an auditor can verify them without QEDRA's database (`qedra audit export`, `qedra audit verify-export`, gateway `GET /v1/audit/export`, approver-only and tenant-scoped). External anchors (`qedra audit anchor`, `qedra audit check-anchors`) detect a consistent rewrite of the whole log by someone with database write access. Dashboard sign-ins logged to its standard output | M13: done |
| Encryption in transit | TLS 1.2+ on the gateway and API (`--tls-cert`) or a declared TLS-terminating proxy; plaintext on non-local addresses refused (docs/DEPLOYMENT.md) | M13 |
| Data retention / residency | Self-hosted only: data stays in the customer's database (SQLite or Postgres). `retention` in the Guard config: finished actions kept for a set number of days but never less than the longest aggregate window + 24h; audit entries removed only after being exported, read back and verified, leaving a checkpoint and an `audit_pruned` entry naming the export's SHA-256 (`qedra guard retain`, run from the customer's scheduler) | M13: done |
