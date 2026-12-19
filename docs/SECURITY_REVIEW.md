# Security review checklist (M13)

Reviewed 2026-12-13 against the code at the commit that adds this file. Each item names its evidence: a test, a
command whose output is in PROGRESS.md (Session 21), or a document. **Status** is one of *done*, *partial* (works,
with a stated limit) or *open* (not done in v1; the risk is stated). This is an internal engineering review, not
an external audit or a certification (see COMPLIANCE.md).

## Isolation and secrets

| # | Check | Status | Evidence |
|---|---|---|---|
| 1 | Analysed code runs only in Docker: no network, read-only source, CPU/memory/process/time limits, unprivileged user, read-only root | done | `tests/integration/test_sandbox.py` (network probe blocked inside, control probe connects outside) |
| 2 | API keys only from environment variables; `.env*` ignored; no key in config files or on the command line | done | `tests/unit/test_repo_hygiene.py::test_no_secrets_files_committable`; Guard principals name `token_env`, never a token |
| 3 | No secret in git history | done | History scan for Paystack, Flutterwave, Anthropic, AWS key patterns and private-key blocks: no match (PROGRESS.md, Session 21) |
| 4 | Payment adapters refuse live keys unless live is explicitly enabled, and refuse a provider answer that reports live mode | done | `tests/unit/test_payout_adapters.py::test_live_keys_are_refused_unless_live_is_explicit`, `::test_paystack_live_answer_is_refused_before_any_transfer` |
| 5 | Third-party benchmark code is never committed without a signed licence manifest | done | `test_repo_hygiene.py::test_bench_requires_signed_licence_manifest`, pre-push hook |

## Guard decision path

| # | Check | Status | Evidence |
|---|---|---|---|
| 6 | No LLM on the decision path (import graph, including imports inside functions; zero LLM calls at runtime) | done | `tests/unit/test_guard_llm_free.py` |
| 7 | Fail closed on every error path (errors, timeouts, missing or stale rates, unloadable facts, malformed calls) | done | M3 and M7 fail-closed tests (`test_guard_engine.py`, `test_guard_service.py`, `test_gateway.py`) |
| 8 | Money never a float: float arguments denied and audited | done | `test_guard_service.py::test_float_amount_is_denied_and_audited` |
| 9 | Rules judge the action, never the agent's explanation; injected transfers blocked | done | M7 payout-agent demo and agent-attack cases (prompt-injection family) |
| 10 | Exactly-once release of held calls; no automatic retry of a money-moving call | done | `test_gateway.py` release tests; Flutterwave sandbox retry test (PROGRESS.md, Session 19) |
| 11 | Concurrent Guard instances on one Postgres database cannot jointly exceed a limit | done | Postgres writer lock; `test_store_backend.py`, CI `postgres` job |

## Identity and access

| # | Check | Status | Evidence |
|---|---|---|---|
| 12 | Gateway identity from server-side bearer tokens only (SHA-256 digests, constant-time compare); bodies cannot claim a user, role or approval | done | `test_gateway.py` |
| 13 | Maker-checker and AND of required roles on approvals; approval re-decides against current state | done | M3 approval tests in `test_guard_engine.py` |
| 14 | Drafted policies activate only through the gateway, by a `policy_editor` other than the requester, with the approved text's hash checked | done | `tests/unit/test_draft_gateway.py`, `test_policy_drafting.py` |
| 15 | Dashboard: per-person sign-in (scrypt), signed `HttpOnly`/`SameSite=Strict`/`Secure` cookies, server-side role checks, same-origin check on writes | done | `dashboard/lib/session.test.ts`, `routes.test.ts` (CI `dashboard` job) |
| 16 | Dashboard brute-force protection | done | 5 failures lock a user id for 15 minutes. With `QEDRA_DASHBOARD_DATABASE_URL` the counter, two-factor replay refusal and signed-out sessions are kept in Postgres, shared by every instance and kept across restarts (`dashboard/lib/shared-state.test.ts`; checked with two instances on Postgres 16). Without it they stay per process. Sign-out now refuses the session server-side until it expires |
| 17 | Single sign-on and multi-factor sign-in | done | OpenID Connect (code + PKCE, signed state/nonce cookie, ID-token signature/iss/aud/exp/nonce checks, optional `amr` second-factor requirement); TOTP for password users with replay refusal and an optional requirement for all. Mapping to users and roles stays in the users file. `dashboard/lib/oidc.test.ts`, `totp.test.ts`, `session.test.ts`; end-to-end against a local mock provider in PROGRESS Session 30 |

## Data, logging and retention

| # | Check | Status | Evidence |
|---|---|---|---|
| 18 | Personal data masked in the audit log; exports never unmask | done | `test_guard_engine.py::test_audit_log_masks_personal_data_and_detects_tampering`, `test_audit_export_retention.py::test_export_payloads_stay_masked` |
| 19 | Audit tampering detected: edited, deleted, reordered and (with an anchor) truncated entries | done | `test_guard_engine.py` tamper tests; `test_audit_export_retention.py::test_tampering_with_an_export_is_detected` |
| 20 | Audit exports verifiable offline, including tenant-scoped exports | done | `qedra audit verify-export`; `test_audit_export_retention.py` |
| 21 | Someone with write access to the database can rewrite the whole chain consistently | done | `qedra audit anchor` appends the head (seq, hash) to a self-chained JSON Lines file outside the database; `qedra audit check-anchors` reports any anchored entry whose hash changed or that disappeared, and any edited or removed anchor line (`qedra/core/runtime/anchor.py`, `tests/unit/test_audit_anchor.py`). The Compose `anchor` job is the only service that mounts the anchor directory. Checked in the Compose stack on Postgres: a consistent rewrite of the whole chain passed the chain check and was caught by the anchors. Residual: root on the VM can edit the file too, so it must also be copied off the VM (docs/DEPLOYMENT.md) |
| 22 | Audit retention removes entries only after a verified export; refuses a tampered log; never overwrites an export | done | `test_audit_export_retention.py::test_audit_is_pruned_only_after_a_verified_export`, `::test_pruning_refuses_a_tampered_log_and_deletes_nothing`, `::test_pruning_needs_an_export_dir_and_never_overwrites` |
| 23 | Action retention never shorter than the longest window + 24h; held actions never dropped | done | `test_audit_export_retention.py::test_action_retention_is_never_shorter_than_the_longest_window_plus_24h`, `::test_held_actions_survive_retention` |
| 24 | Data residency | done | Self-hosted only; Guard sends nothing to third parties; Verify and drafting send code or SOPs only to the configured LLM provider, which can be a local model |

## Network and supply chain

| # | Check | Status | Evidence |
|---|---|---|---|
| 25 | TLS 1.2+ on gateway and API, or a declared TLS proxy; plaintext refused on non-local addresses | done | `tests/unit/test_serving.py`; docs/DEPLOYMENT.md |
| 26 | Rate limiting on the gateway and API | done | Gateway: token buckets per token (20/s, burst 60) and, for requests without a valid token, per client address (2/s, burst 10). REST API: its token (10/s, burst 30), addresses without a valid token (2/s, burst 10), new jobs (0.2/s, burst 10) and at most 20 queued or running jobs. Both: `X-Forwarded-For` believed only from configured trusted proxies; 429 with `Retry-After`, never decided, recorded or turned into a job; bounded key table (`qedra/core/ratelimit.py`, `tests/unit/test_ratelimit.py`, `tests/unit/test_api_ratelimit.py`). Gateway checked through the Compose stack; API checked against a running `qedra api serve`. Limits are per process by default; with Guard `"shared": true` / API `--shared-rate-limit` the buckets live in the database and every process shares them (`qedra/core/ratelimit_sql.py`, `tests/unit/test_ratelimit_sql.py`, run on SQLite and Postgres 16) |
| 27 | Dependencies locked; images pinned by digest; CI actions pinned by commit | done | `uv.lock`, `package-lock.json`, Dockerfiles, `.github/workflows/*.yml` |
| 28 | Known-vulnerability scan of dependencies | done | `.github/workflows/deps-audit.yml`: `pip-audit` 2.10.1 on every locked Python package (all extras) and `npm audit` for gateway and dashboard, on every push and pull request and weekly. Fails on any known vulnerability in runtime dependencies and on high or critical ones in build and test dependencies. A control run on `requests==2.19.0` exits 1 |
| 29 | Toolchain caveats (solc, Halmos, Slither, Z3, anvil) documented and each mapped to a test or an UNKNOWN path | done | docs/TOOLCHAIN_LIMITS.md, `test_toolchain_limits_doc.py` |
| 30 | Dashboard self-service sign-up and password reset | done | Sign-ups are pending until a users-file `admin` approves them; self-service accounts can hold only viewer, scanner and policy_editor (never approver, auditor or admin), so sign-up cannot reach Guard or grant power over money. Reset links are one-time, 30-minute, stored as SHA-256, issued only by an admin, and only for self-service accounts. Approval, role change, disable and reset end earlier sessions. Sign-up limited to 20 an hour and 100 pending, per process. `dashboard/lib/accounts.test.ts`; end-to-end in a browser (PR description) |

## Open items carried into v1.0

- None from this list: #17, #21 and #26 were closed in Sessions 28 to 30.
