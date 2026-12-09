# COMPLIANCE

**QEDRA is not certified** under any standard (SOC 2, ISO 27001, PCI DSS or otherwise). This document maps QEDRA's
controls to common audit expectations so that customers can use them as evidence in their own programmes. It is
completed in M13; at M0 only the engineering controls below exist.

| Expectation | QEDRA control | Status |
|---|---|---|
| Change management | All changes via reviewed commits; CI gates (lint, strict typing, tests) on every PR | M0: CI defined |
| Supply chain | Dependencies locked (`uv.lock`), base images pinned by digest, CI actions pinned by SHA | M0 |
| Isolation of untrusted input | Docker sandbox (see SECURITY.md) | M0 |
| Access control (policy editing, approvals) | RBAC, maker-checker | planned M7/M13 |
| Logging and audit trail | Hash-chained append-only decision log, tamper detection, export | planned M3/M13 |
| Data retention / residency | Self-hosting, configurable retention | planned M13 |
