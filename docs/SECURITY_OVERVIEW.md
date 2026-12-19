# QEDRA security overview

**For security, risk and procurement teams evaluating QEDRA.** Part A describes what QEDRA is, where it runs, what
data it touches and how it is protected. Part B answers the questions found in standard vendor security
questionnaires (SIG Lite, CAIQ and similar), so you can copy the answers into your own forms.

Statements are about QEDRA v0.1 as built in this repository; each points to the evidence (code, test or document)
so your team can check it. Items marked **[company]** describe QEDRA the company rather than the software and must
be completed by QEDRA before this document is sent to a customer.

> **Current status, stated plainly.** QEDRA is **pre-alpha** and **not certified** (no SOC 2 report, no
> ISO 27001 certificate, no external penetration test yet). It is offered for **pilots, including shadow-style
> evaluations that cannot block or move money**. Use with live funds is not recommended until the items in
> "Roadmap" are complete. Last updated: 2026-12-19.

---

## Part A: How QEDRA is built and protected

### A1. What QEDRA does

QEDRA checks money-moving software before it acts:

- **Qedra Guard** sits between an AI agent (or any service) and the tools it calls, such as a payout API. Every
  proposed call is decided against the customer's written policies: **allow**, **hold** for human approval, or
  **deny**. Guard has no machine-learning model in its decision path; decisions are deterministic and audited.
- **Qedra Verify** analyses Solidity smart contracts for vulnerabilities, using static analysis, fuzzing, symbolic
  execution and, optionally, an LLM. A finding is reported only when a generated test reproduces it.

### A2. Deployment models

| Model | Who operates it | Where customer data lives |
|---|---|---|
| **Self-hosted** (recommended for production) | The customer, in its own cloud or data centre, from QEDRA's container images with Docker Compose or Kubernetes (Helm) | Only in the customer's infrastructure. QEDRA staff have no access. |
| **QEDRA-operated pilot instance** | QEDRA, on a dedicated virtual machine for that customer **[company: cloud provider and region]** | That VM and its encrypted backups in a private storage bucket in the same region. |

QEDRA has **no multi-tenant SaaS** today: no customer shares a running instance with another.

### A3. Architecture

```
 Agents / services ──HTTPS──▶ Caddy (TLS) ──▶ Guard gateway ──▶ payout provider (Paystack, Flutterwave, ...)
 People (browser) ───HTTPS──▶      │       ──▶ Dashboard          (only on allow)
 CI (scans)       ───HTTPS──▶      │       ──▶ REST API ──▶ job queue ──▶ scan worker ──▶ sandbox containers
                                   └─────────▶ PostgreSQL (decisions, audit log, jobs, sign-in state)
```

- One public entry point (Caddy) terminates TLS and routes by path. Guard, the API, the dashboard and the database
  are not reachable from the internet directly (`deploy/Caddyfile`, `deploy/compose.yml`).
- The internet-facing REST API has **no access to Docker**. Only a separate worker process, which listens on no
  port, starts analysis sandboxes (`SECURITY.md`, "Who holds the Docker socket").
- Monitoring endpoints (`/metrics`) need a token and are refused at the edge.

### A4. Data QEDRA processes

| Data | Example | Where stored | Protection |
|---|---|---|---|
| Proposed tool calls | Payout amount, currency, beneficiary account number | Customer's QEDRA database | Arguments of held calls kept to execute them exactly as approved; never written to logs. Personal data masked in the audit log at write time. |
| Decisions and audit log | Verdict, rule, approver, timestamps | Customer's QEDRA database | Hash-chained, append-only, tamper-evident, with off-database anchors and offline-verifiable exports. |
| User accounts | Name/id, roles, password hash, TOTP secret | Dashboard users file and database | scrypt password hashes; secrets readable only by the service. |
| Smart-contract source code | Customer's Solidity repository | Customer's server, analysis sandbox | Read-only, no network; sent to an LLM only if configured (below). |
| Secrets | API tokens, payout provider keys | Environment variables / secret store | Never in config files, the command line, logs or git. |

QEDRA does **not** store card numbers (no PCI DSS cardholder data) and does not need special-category personal data.

**Third parties.** Guard sends nothing to any third party except the payout provider the customer configured, and
only for allowed calls. Verify's optional LLM stage sends the project's own Solidity sources to the LLM provider
the customer configures, which can be a model hosted by the customer; with no LLM configured, nothing leaves.

### A5. Security controls

**Access control and identity**

- Every API caller is identified by a server-issued bearer token, stored only as a SHA-256 digest and compared in
  constant time. Nothing in a request can claim an identity, role or approval (unknown fields are refused).
- Separation of duties: agent tokens cannot approve; approver tokens cannot propose or execute; the person who
  proposed a call (or the user it acts for) cannot approve it; held calls can require several roles together.
- Dashboard: individual accounts, roles checked on the server for every page and request (viewer, scanner,
  policy_editor, approver, auditor, admin); single sign-on via OpenID Connect; TOTP two-factor, which can be made
  compulsory; lockout after five attempts in 15 minutes, enforced atomically across instances; 8-hour sessions
  that signing out revokes server-side.

**Fail-closed design.** Any error, timeout, missing fact or malformed request results in a denial, which is
audited. Client SDKs execute a call only on an explicit, well-formed allow. Money amounts sent as floating-point
numbers are refused.

**Exactly-once execution.** Idempotency keys block duplicate payouts; an approved call can be executed only once,
with the arguments that were approved; Guard never automatically retries a money-moving call.

**Audit and logging.** Every decision (requests refused before a decision, such as an unknown token or a
malformed body, appear only in access logs), approval, rejection, execution result and policy change is recorded in a
hash-chained log. Tampering (edits, deletions, reordering, truncation) is detectable; exports can be verified
offline by an auditor without access to QEDRA. Logs are structured JSON on standard output for the customer's
log platform.

**Encryption.** In transit: TLS 1.2+ everywhere outside the host (automatic certificates from Let's Encrypt); the
services refuse plain HTTP on non-local addresses. At rest: the cloud provider's disk encryption on the VM and
database volume; backups additionally encrypted with AES-256 (GPG) before leaving the server.

**Isolation of untrusted code.** Analysed contracts and generated tests run in Docker containers with no network,
read-only source, no capabilities, an unprivileged user, a read-only root filesystem and CPU, memory, process and
time limits. Tested in `tests/integration/test_sandbox.py`.

**Abuse protection.** Rate limits per token and per client address on every API; a 2 MiB request size limit at
the edge.

**Payment safety.** Payout adapters refuse live provider keys unless live mode is explicitly enabled, and refuse
any provider answer that reports live mode when test mode was intended.

**Secure development.** All changes go through pull requests with automated checks: linting, strict type checking,
over 750 automated tests (Python and TypeScript), a PostgreSQL test job, container builds, secret scanning
(GitGuardian), automated code review, and a weekly and per-change known-vulnerability scan of every dependency
(`pip-audit`, `npm audit`), which fails the build on any known vulnerability. Dependencies are locked to exact versions; container base images and CI actions are
pinned by digest or commit.

**Availability and recovery.** Nightly encrypted backups of all databases, configuration and audit anchors,
copied off the server to private, versioned cloud storage; a documented and tested restore procedure
(`docs/BACKUPS.md`). Multiple Guard, API, worker and dashboard instances can share one database for redundancy.
Health and Prometheus metrics endpoints for monitoring.

### A6. What QEDRA does not cover

QEDRA decides whether an action matches the customer's policies. It does not replace the customer's own controls
over its payout provider accounts, signer keys or policy content; it cannot stop actions that bypass it; and a
policy that permits a harmful action will allow it (policy analysis helps find such gaps). See "What QEDRA does
not cover" in `README.md`.

### A7. Roadmap to production readiness

| Item | Status |
|---|---|
| External penetration test | Planned **[company: date]** |
| SOC 2 Type I, then Type II | Planned; policy set in `docs/policies/` |
| ISO 27001 | Under consideration |
| Independent accuracy benchmark of Verify (milestone M12) | Not yet run |
| Nigeria Data Protection Act compliance audit (via a licensed DPCO) | Planned **[company]** |
| Managed, highly available database for the operated offering | Planned |

---

## Part B: Questionnaire answers

Answers: **Yes**, **No**, **Partial** (with the limit stated) or **N/A**. "Self-hosted" means the customer
operates QEDRA; most infrastructure controls are then the customer's own.

### B1. Company and governance

| Question | Answer |
|---|---|
| Legal entity, registration number, address | **[company]** |
| Do you have a named person responsible for security? | **[company]** Yes: [name, title], security@[domain] |
| Do you have documented information security policies? | Yes. A full policy set (information security, access control, change management, incident response, business continuity, vendor management, data handling, risk, vulnerability management, logging, encryption, acceptable use) in `docs/policies/`, approved by management on **[company: date]** and reviewed yearly. |
| Do you hold SOC 2, ISO 27001 or similar? | **No**, not yet. Controls are mapped to SOC 2 and ISO 27001 (`docs/policies/README.md`, `COMPLIANCE.md`). |
| Has an external party tested your security? | **No**, not yet. An internal security review is documented in `docs/SECURITY_REVIEW.md`. |
| Do you carry cyber or professional liability insurance? | **[company]** |
| Do employees sign confidentiality agreements and receive security training? | **[company]** Required by the Acceptable Use and Personnel Security policy. |
| Are background checks performed? | **[company]** Where lawful, for staff with production access. |

### B2. Data protection and privacy

| Question | Answer |
|---|---|
| What customer data do you process? | Part A4. |
| Where is data stored? Can we choose the region? | Self-hosted: wherever you run it. Operated pilot: a dedicated VM in **[company: region]**; other regions on request. |
| Is customer data shared with third parties or subprocessors? | Self-hosted: no subprocessor of QEDRA's. Operated pilot: the cloud provider **[company: name]**. Verify's LLM provider only if you enable it. Guard: your payout provider only. |
| Is customer data used to train AI models? | **No.** QEDRA trains no models on customer data. If you enable Verify's LLM stage, choose a provider whose terms exclude training, or a self-hosted model. |
| Is personal data masked or minimised? | Yes. Masked in audit records and logs; only the arguments of held calls are kept unmasked, to execute them exactly as approved. |
| Is data encrypted at rest and in transit? | Yes. A5, "Encryption". |
| Retention and deletion | Configurable: finished actions after a set number of days (never shorter than the longest policy window + 24 h); audit entries only after a verified export. Operated pilot data and backups are deleted within **[company: 30]** days of the end of the pilot, sooner on request. |
| Do you comply with the NDPA / GDPR? | **[company]** Data processing agreement available; QEDRA acts as processor for operated pilots. |
| Can you support data subject requests? | Yes, through the customer (the controller). |

### B3. Access control

| Question | Answer |
|---|---|
| Unique accounts per person? | Yes, for dashboard users and approver tokens; shared accounts are not supported for approvals. |
| MFA? | Yes: TOTP (can be compulsory) or your identity provider's MFA via single sign-on, which QEDRA can require. |
| SSO? | Yes, OpenID Connect (Okta, Microsoft Entra ID, Google and others). |
| Role-based access and least privilege? | Yes, six roles checked server-side; agent and approver credentials separated. |
| Separation of duties for sensitive actions? | Yes, maker-checker on every held call, and on approving AI-drafted policies (the requester cannot approve; a `policy_editor` must). |
| Password storage | scrypt (N=2^15) with per-user salt. |
| Session management | 8-hour signed `HttpOnly`, `SameSite=Strict`, `Secure` cookies; server-side revocation on sign-out. |
| Brute-force protection | Lockout after five attempts per user id in 15 minutes; API rate limits. |
| Who at QEDRA can access customer data? | Self-hosted: nobody. Operated pilot: **[company: named engineers]**, with SSH keys and MFA on the cloud account, access logged by the cloud provider. |

### B4. Application security

| Question | Answer |
|---|---|
| Secure development lifecycle? | Yes. Pull requests with automated tests, strict typing, linting and secret scanning on every change, and automated code review on pull requests (A5). |
| Dependency and vulnerability scanning? | Yes, `pip-audit` and `npm audit` on every change and weekly; a known vulnerability fails the build. |
| Static analysis? | Partial: linting (ruff), strict type checking (mypy, TypeScript) and automated AI code review; no dedicated SAST product yet. |
| Penetration testing? | **No**, planned before general availability. |
| OWASP Top 10 addressed? | Yes, by design: no SQL built from strings (SQLAlchemy), strict input validation, same-origin checks on state-changing requests, no server-side rendering of user HTML, security headers (HSTS, `nosniff`, `X-Frame-Options: DENY`), constant-time token comparison. |
| Is AI used in decisions about our transactions? | **No.** Guard's decision path contains no AI model (checked by an automated import-graph test). AI is optional in Verify and in drafting policies; drafts take effect only after human approval. |
| Can the vendor's code be reviewed? | **[company]** Source review under NDA on request. |

### B5. Infrastructure and operations

| Question | Answer |
|---|---|
| Hosting provider and certifications | Self-hosted: yours. Operated pilot: **[company: e.g. Google Cloud]**, which holds SOC 2 and ISO 27001. |
| Network security | Single TLS entry point; internal services not exposed; SSH restricted to administrators' keys; cloud firewall allows only 22 (admin), 80 and 443. |
| Containers hardened? | Services run as non-root users; the Kubernetes chart sets read-only root filesystems, drops all capabilities and disables service-account tokens. |
| Logging and monitoring | Structured logs, Prometheus metrics, health checks; uptime alerting on the operated pilot **[company]**. |
| Backups | Nightly, AES-256 encrypted, off the server, versioned storage, 7 days local and per bucket policy remotely; restore procedure documented and tested. |
| Business continuity / disaster recovery | Documented (`docs/policies/business-continuity.md`). Target for the operated pilot: restore within 4 hours (RTO), losing at most 24 hours of data (RPO). |
| Uptime commitment (SLA) | **[company]** None during pilots; to be agreed for production. |
| Change management in production | Versioned releases with published image digests; deployments follow `docs/RELEASES.md`; changes reviewed before merging. |

### B6. Incident response

| Question | Answer |
|---|---|
| Documented incident response plan? | Yes, `docs/policies/incident-response.md`. |
| Breach notification time | Customers are told without undue delay and within **72 hours** of QEDRA becoming aware of an incident affecting their data. |
| Tamper detection | Hash-chained audit log, external anchors, offline-verifiable exports. |
| How to report a vulnerability | Privately to security@**[company domain]**; see `SECURITY.md`. |
| Any breaches in the last 3 years? | **[company]** None. |

### B7. Payments-specific

| Question | Answer |
|---|---|
| Can QEDRA move money on its own? | Only through the payout account and credentials **you** configure, and only for calls your policy allows or your approvers approve. |
| What stops duplicate payments? | Idempotency keys checked by Guard, plus the provider's own reference checks; held calls execute at most once. |
| What happens if QEDRA is down? | Calls are not executed (fail closed). Your agent or service receives a deny and can queue or escalate. |
| Can QEDRA be bypassed? | Only by code that calls the provider directly. Restrict payout credentials so only the Guard executor holds them. |
| Live vs test mode | Live keys are refused unless live mode is explicitly enabled; test-mode adapters refuse live-mode answers. |

---

Questions not covered here: security@**[company domain]**.
