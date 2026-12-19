# QEDRA information security policies

These policies define how QEDRA (the company) protects its systems, its code and its customers' data. They are
written for a small team building and operating QEDRA, and they reflect the controls this repository already
implements, so an auditor can trace each policy to working evidence.

**Status: draft templates, not yet adopted.** Before they count for SOC 2 or ISO 27001:

1. Replace every **[bracketed]** item (company name, people, dates, tools you choose).
2. Have management approve them (record the date and approver in each policy's header and in the table below).
3. Have every employee and contractor read and acknowledge them, and keep the acknowledgements.
4. Operate them: an auditor tests that you did what they say over time (SOC 2 Type II: usually 3 to 12 months).
5. Review them at least once a year and after any major change.

A compliance automation platform can host these policies, collect acknowledgements and gather evidence
automatically. These documents are not legal advice; have counsel review the data protection and contractual
parts for the countries you operate in.

## The policies

| # | Policy | What it covers |
|---|---|---|
| 1 | [Information Security Policy](information-security.md) | Scope, roles, commitments; the umbrella for the others |
| 2 | [Access Control](access-control.md) | Accounts, MFA, least privilege, reviews, offboarding |
| 3 | [Change Management and Secure Development](change-management.md) | Code review, CI gates, releases, production changes |
| 4 | [Incident Response](incident-response.md) | Detecting, handling and reporting security incidents |
| 5 | [Business Continuity and Disaster Recovery](business-continuity.md) | Backups, restore tests, RTO and RPO |
| 6 | [Vendor and Third-Party Management](vendor-management.md) | Assessing and monitoring suppliers and subprocessors |
| 7 | [Data Classification, Handling and Retention](data-handling.md) | Data classes, privacy, retention and deletion |
| 8 | [Risk Management](risk-management.md) | Risk assessment, register and treatment |
| 9 | [Vulnerability and Patch Management](vulnerability-management.md) | Scanning, patching timelines, penetration tests |
| 10 | [Logging and Monitoring](logging-monitoring.md) | What is logged, alerting, review |
| 11 | [Encryption and Key Management](encryption.md) | Cryptography in transit and at rest, secrets |
| 12 | [Acceptable Use and Personnel Security](acceptable-use.md) | Staff conduct, devices, onboarding, training |

## Approval record

| Policy set version | Approved by | Date | Notes |
|---|---|---|---|
| 0.1 | **[name, title]** | **[date]** | Initial adoption |

## Mapping to SOC 2 and ISO 27001

SOC 2 references are the 2017 Trust Services Criteria (revised points of focus, 2022): Common Criteria CC1 to CC9,
plus Availability (A1) and Confidentiality (C1). ISO references are ISO/IEC 27001:2022 Annex A controls.

| SOC 2 criteria | ISO 27001:2022 Annex A | Policies | Evidence already in this repository |
|---|---|---|---|
| CC1.1–CC1.5 Control environment | 5.1–5.4, 6.1–6.6 | 1, 12 | This policy set; roles in policy 1 |
| CC2.1–CC2.3 Communication and information | 5.1, 5.10, 5.37 | 1, 4, 12 | `SECURITY.md`, `docs/SECURITY_OVERVIEW.md` |
| CC3.1–CC3.4 Risk assessment | 5.7, 5.8 (and clause 6.1) | 8 | `docs/SECURITY_REVIEW.md` (internal review) |
| CC4.1–CC4.2 Monitoring activities | 5.35, 5.36, 8.16 | 8, 10 | CI results, dependency audit workflow |
| CC5.1–CC5.3 Control activities | 5.1, 5.37 | All | — |
| CC6.1 Logical access | 5.15, 5.16, 5.18, 8.2, 8.3, 8.5 | 2 | Token auth, roles, SSO and TOTP (`dashboard/lib/`, `gateway.py`) |
| CC6.2–CC6.3 Provisioning and removal | 5.16, 5.18 | 2 | Users file and principals config; quarterly review records **[to create]** |
| CC6.6 Boundary protection | 8.20–8.22 | 2, 11 | `deploy/Caddyfile`, firewall rules |
| CC6.7 Data in transit | 8.24, 5.14 | 11 | TLS enforcement (`tests/unit/test_serving.py`) |
| CC6.8 Malicious software | 8.7, 8.19 | 9, 12 | Analysis sandbox (`SECURITY.md`), locked dependencies |
| CC7.1 Vulnerability detection | 8.8 | 9 | `.github/workflows/deps-audit.yml` |
| CC7.2–CC7.3 Monitoring and evaluating events | 8.15, 8.16 | 10 | Audit log, metrics, structured logs |
| CC7.4–CC7.5 Incident response and recovery | 5.24–5.28 | 4, 5 | Incident register **[to create]** |
| CC8.1 Change management | 8.25–8.28, 8.32 | 3 | Pull requests, `.github/workflows/ci.yml`, `docs/RELEASES.md` |
| CC9.1 Business disruption risk | 5.29, 5.30 | 5, 8 | `deploy/backup.sh`, `docs/BACKUPS.md` |
| CC9.2 Vendor risk | 5.19–5.23 | 6 | Vendor register **[to create]** |
| A1.1–A1.3 Availability | 8.6, 8.13, 8.14 | 5, 10 | Backups, restore test record **[to create]**, health checks |
| C1.1–C1.2 Confidentiality | 5.12, 5.13, 8.10, 8.11 | 7, 11 | Masking in audit log, retention (`qedra guard retain`) |
| P (Privacy), if in scope | 5.34 | 7 | Data processing agreement **[to create]** |

## Records to keep (evidence auditors ask for)

Policies alone are not enough; keep these records from the day you adopt the policies:

- Policy acknowledgements by every person (policy 12).
- Quarterly access reviews (policy 2).
- Pull request history and CI results (automatic in GitHub; policy 3).
- Incident register, even if empty, and post-incident reviews (policy 4).
- Backup logs and at least a yearly restore test record (policy 5).
- Vendor register with each review (policy 6).
- Risk register, reviewed at least yearly (policy 8).
- Vulnerability scan results and remediation tickets; penetration test reports (policy 9).
- Security training completion (policy 12).
