# COMPLIANCE

**QEDRA is not certified** under any standard (SOC 2, ISO 27001, PCI DSS or otherwise). This document maps QEDRA's
controls to common audit expectations so that customers can use them as evidence in their own programmes. It is
completed in M13; at M0 only the engineering controls below exist.

| Expectation | QEDRA control | Status |
|---|---|---|
| Change management | All changes via reviewed commits; CI gates (lint, strict typing, tests) on every PR | M0: CI defined |
| Supply chain | Dependencies locked (`uv.lock`), base images pinned by digest, CI actions pinned by SHA | M0 |
| Isolation of untrusted input | Docker sandbox (see SECURITY.md) | M0 |
| Access control (policy editing, approvals) | Guard: separate agent and approver tokens per principal, maker-checker per action, AND of required roles (M3/M7). Dashboard: per-person sign-in, roles viewer/scanner/policy_editor/approver/auditor checked server-side, each approver acting with their own Guard token (M13). Policies are activated by changing the Guard config, so that change goes through the customer's own change management; there is no in-product activation | M13: in progress (no SSO/MFA) |
| Logging and audit trail | Hash-chained append-only decision log with tamper detection (M3); JSON/CSV export from the dashboard (M9); dashboard sign-ins logged to its standard output | M3/M9; retention settings planned M13 |
| Encryption in transit | TLS 1.2+ on the gateway and API (`--tls-cert`) or a declared TLS-terminating proxy; plaintext on non-local addresses refused (docs/DEPLOYMENT.md) | M13 |
| Data retention / residency | Self-hosting, configurable retention | planned M13 |
