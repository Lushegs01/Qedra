# QEDRA API guide

For developers connecting an AI agent, a payments service or a CI pipeline to QEDRA. It covers:

1. [Concepts](#1-concepts): what Guard decides, and the three verdicts.
2. [Authentication](#2-authentication), [errors](#3-errors-and-status-codes) and [rate limits](#4-rate-limits).
3. [Guard gateway reference](#5-guard-gateway-reference): checking and executing tool calls, approvals, audit.
4. [Integration patterns](#6-integration-patterns): the TypeScript SDK, the MCP proxy, the Python decorator.
5. [REST API reference](#7-rest-api-reference): Verify scans and policy analysis.

Everything here describes the v0.1 code in this repository (`qedra/adapters/payments/gateway.py`,
`qedra/api/app.py`, `gateway/src/`). QEDRA is pre-alpha: endpoints may change before 1.0, and each release's notes
will list any change.

---

## 1. Concepts

An agent (or any service) proposes a **tool call**: a tool name, such as `transfer_funds`, and its JSON arguments.
Guard decides the call against the customer's PLX policies (`docs/PLX.md`) and the current state (amounts already
paid today, the beneficiary's age, and so on) and answers with one **verdict**:

| Verdict | Meaning | What your code must do |
|---|---|---|
| `allow` | Policy permits this exact call now. | Execute it, then report the outcome (or let the gateway execute it). |
| `hold` | Policy needs human approval first. `required_roles` says whose. | Do not execute. Wait until it is approved, then claim or release it. |
| `deny` | Policy forbids it, or something went wrong. `reason` says which. | Do not execute. Never retry it unchanged. |

Rules for every integration:

- **Fail closed.** Execute only on a well-formed HTTP 200 answer whose `verdict` is exactly `allow` and whose
  `duplicate_of` is null. A timeout, a network error, a 5xx, an unreadable body or an unknown verdict all mean
  "do not execute". The SDKs below already behave this way.
- **Guard never calls an LLM** on the decision path, and decisions are deterministic for the same policy and state.
- **Rules judge the action, not the explanation.** Nothing an agent writes in its arguments can claim an identity,
  a role or an approval: identity comes only from the token (section 2), and unknown body fields are refused.
- **Idempotency.** Send an `idempotency_key` with every call that moves money, for example your payment
  reference. A retry with the same key is answered as a duplicate (`409`, `duplicate_of` set) and never executed
  twice. The key can also be read from an argument the tool's overlay names (see the MCP proxy's
  `QEDRA_IDEMPOTENCY_FIELDS`).
- **Every decision is audited**, including denials and errors, in a hash-chained log (section 5.4). Requests
  refused before a decision is made (no or unknown token, rate limited, or a body that fails validation, `422`)
  are not decisions and are not in the audit log; they appear only in the access logs.

A held call expires 24 hours after it was held unless approved (a deny with reason `approval_expired` afterwards).

---

## 2. Authentication

Every endpoint except `GET /v1/health` needs a bearer token:

```http
Authorization: Bearer <token>
```

**Guard gateway tokens** are issued by the operator in the Guard config (`deploy/config/guard.json`), one per
principal (`deploy/init.py` writes a starting config). The config names the environment variable holding each token; the token itself is never in a file:

```json
"principals": [
  {"token_env": "QEDRA_AGENT_TOKEN", "role": "agent", "tenant": "acme", "agent_id": "payout-agent",
   "user": {"id": "u-ops", "roles": ["ops"], "role": "ops"}},
  {"token_env": "QEDRA_LEAD_TOKEN", "role": "approver", "tenant": "acme",
   "approver": {"id": "u-lead", "roles": ["finance_lead"]}}
]
```

| Role | Can | Cannot |
|---|---|---|
| `agent` | Propose calls (`/v1/check`, `/v1/tools/...`), claim or release its own approved calls, report execution. | Approve, reject, read the audit log. |
| `approver` | List held calls, approve, reject, read and export the audit log, review policy drafts (with `policy_editor`). | Propose or execute calls. |

- Each agent token is bound to one tenant, agent id and acting user. Each approver token is one person with their
  roles. Give every agent and every person their own token: approvals require distinct approvers (maker-checker).
- Tokens are stored by the gateway only as SHA-256 digests and compared in constant time.
- Generate tokens with at least 32 random bytes, for example `openssl rand -hex 32`.
- To revoke a token, remove its principal (or change the variable) and restart Guard.

**REST API token**: one token, `QEDRA_API_TOKEN`, for every REST endpoint.

**Base URLs** with the Compose stack (`deploy/compose.yml`), behind Caddy and TLS:

| Service | Base URL |
|---|---|
| Guard gateway | `https://<your-domain>/guard` (so `POST https://<your-domain>/guard/v1/check`) |
| REST API | `https://<your-domain>/rest` |

Run on its own, Guard listens on `127.0.0.1:8787` and the REST API on `127.0.0.1:8790` (`qedra guard serve`,
`qedra api serve`). On any other address they require TLS (`--tls-cert`/`--tls-key`) or `--behind-tls-proxy`.

---

## 3. Errors and status codes

### Guard gateway

| Status | Meaning |
|---|---|
| `200` | Allowed (and, on `/v1/tools/...`, executed); or a successful read. |
| `202` | Held for approval. |
| `403` | Denied by policy or by a fail-closed check; or the token has the wrong role for this endpoint. |
| `404` | No executor registered for the tool; policy drafts not enabled. |
| `409` | Duplicate retry (`duplicate_of` set), or an approval, release or claim that was refused. |
| `401` | Missing or unknown token. |
| `422` | Body failed validation (wrong type, unknown field, too long). |
| `429` | Rate limited. Wait for `Retry-After` seconds. Nothing was decided or recorded. |
| `500` | Gateway error. Treat as deny. |
| `502` | The tool's executor failed after an allow. The failure is recorded on the action. |

**Every error answers with a deny body**, so a client that only reads `verdict` still fails closed:

```json
{"verdict": "deny", "reason": "unknown token"}
```

Reasons that do not come from a policy rule:

| `reason` | Cause |
|---|---|
| `default_deny` | No rule allowed the call. |
| `no_policy` | No active policy covers this tool. |
| `schema_violation` | Arguments do not match the tool's schema. |
| `invalid_call` | The call cannot be represented safely, for example a money amount sent as a float. Send amounts as integers in minor units or as strings. |
| `context_unavailable` | Facts the policy needs (user, beneficiary, exchange rates) could not be loaded. |
| `unknown_fact` | A rule needed a fact that is missing or stale. |
| `idempotency_collision` | The idempotency key was used before for a different call. |
| `approval_expired`, `approval_rejected` | The held call expired or an approver rejected it. |
| `engine_error` | An internal error while deciding. |
| `rate_limited`, `gateway_error` | Section 4; an unexpected server error. |

A rule's own reason (for example `daily payout limit exceeded`) is returned as written in the policy.

### REST API

Errors use FastAPI's shape, `{"detail": "..."}`. `401` missing or unknown token, `400` bad project path,
`404` unknown job or report, `409` the job is not finished, `422` validation, `429` rate limited or
`queue_full` (with `Retry-After`).

---

## 4. Rate limits

| Service | Limit (defaults) |
|---|---|
| Guard, per token | 20 requests/s, bursts of 60 |
| Guard, requests without a valid token, per client address | 2/s, bursts of 10 |
| REST API, the token | 10/s, bursts of 30 |
| REST API, new jobs (`POST /v1/scans`, `/v1/policy/analyses`) | one every 5 s, bursts of 10; refused while 20 jobs are pending |
| REST API, without a valid token, per address | 2/s |

`/v1/health` is exempt. A refused request gets `429`, a `Retry-After` header (seconds) and, on Guard, a deny body
with reason `rate_limited`. Operators can change Guard's limits in its config (`rate_limit`) and share them across
several instances (`docs/DEPLOYMENT.md`).

---

## 5. Guard gateway reference

All bodies are JSON. Unknown fields are refused (`422`).

### 5.1 Decision object

Returned by `/v1/check`, `/v1/tools/{tool}`, approve and reject:

```json
{
  "action_id": "7f3c2a9e-...",
  "verdict": "hold",
  "reason": "payouts over NGN 500,000 need a finance lead",
  "required_roles": ["finance_lead"],
  "duplicate_of": null,
  "policy_version": "payouts@3",
  "fired": ["payouts over NGN 500,000 need a finance lead"]
}
```

| Field | Type | Notes |
|---|---|---|
| `action_id` | string | Identifies this call from now on (approve, claim, release, audit). |
| `verdict` | `allow` \| `hold` \| `deny` | |
| `reason` | string \| null | The deciding rule's text, or a code from section 3. |
| `required_roles` | string[] | Roles whose approvals a held call still needs (all of them). |
| `duplicate_of` | string \| null | Set when this was a retry of an earlier call: never execute. |
| `policy_version` | string | Policy name and version that decided. |
| `fired` | string[] | Every rule that matched. |
| `result` | any | Only on `/v1/tools/{tool}` after execution: the executor's return value. |

### 5.2 Agents

#### `POST /v1/check`: decide without executing

Your code executes the call itself, and only on `allow`. Agent token.

```bash
curl -s https://qedra.example.com/guard/v1/check \
  -H "Authorization: Bearer $QEDRA_AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"tool": "transfer_funds",
       "arguments": {"amount": "250000.00", "currency": "NGN", "account_number": "0123456789", "bank_code": "057"},
       "idempotency_key": "payout-2026-12-19-0042"}'
```

| Body field | Type | Required |
|---|---|---|
| `tool` | string, 1–200 chars | yes |
| `arguments` | object | no (default `{}`) |
| `idempotency_key` | string, up to 200 chars | strongly recommended for money-moving tools |

Answers: `200` allow, `202` hold, `403` deny, `409` duplicate, with the decision object.

After executing an allowed call, report the outcome (below). Without that report, the action stays "allowed, not
known to have run".

#### `POST /v1/tools/{tool}`: decide and execute

Guard executes the call through the executor the operator registered for `{tool}` (for example the Paystack or
Flutterwave payout adapter), only on `allow`, and records the outcome. Agent token.

```bash
curl -s https://qedra.example.com/guard/v1/tools/transfer_funds \
  -H "Authorization: Bearer $QEDRA_AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"arguments": {"amount": "250000.00", "currency": "NGN", "account_number": "0123456789", "bank_code": "057"},
       "idempotency_key": "payout-2026-12-19-0042"}'
```

Body: `arguments`, `idempotency_key`. Answers as `/v1/check`; on allow, `200` with `result`. `404` if no executor
is registered, `502` if the executor failed.

#### `POST /v1/actions/{action_id}/executed`: report the outcome

Agent token. Body `{"ok": true}` or `{"ok": false, "detail": "provider timeout"}` (`detail` up to 200 chars).
Answer `{"recorded": true}`.

#### `POST /v1/held/{action_id}/claim`: take an approved call to execute yourself

Agent token; only the agent that proposed the call. Succeeds once, after the call is approved; the arguments come
from Guard's database, exactly as decided.

```json
{"action_id": "7f3c2a9e-...", "verdict": "allow", "tool": "transfer_funds", "arguments": {"amount": "250000.00", "...": "..."}}
```

Execute those arguments (not your own copy), then report with `/executed`. `409` if not approved, already
claimed, expired or rejected.

#### `POST /v1/held/{action_id}/release`: let Guard execute an approved call

As claim, but Guard runs the registered executor. Answer `{"action_id": "...", "verdict": "allow", "result": ...}`.

### 5.3 Approvers

#### `GET /v1/held`: the approvals inbox

Approver token. Held calls of the token's tenant, with personal data masked:

```json
[{"action_id": "7f3c2a9e-...", "tool": "transfer_funds", "actor": "payout-agent",
  "required_roles": ["finance_lead"], "decision": {"...": "..."}}]
```

#### `POST /v1/held/{action_id}/approve`

Approver token. Records this person's approval; Guard then re-decides the call against the current policy and
state. Answers with the decision object: `200` allow once every required role has approved, `202` still held
(more roles needed), `403` denied on re-decision. `409` if refused: the call is no longer held (approved, rejected
or expired), the approver proposed it or is the user it acts for (maker-checker), or the approver holds none of
the roles still outstanding.

#### `POST /v1/held/approve-bulk`

Approver token. Body `{"action_ids": ["...", "..."]}` (1–200). Each call is approved and re-decided on its own, in
the order it was held, so each sees the effect of the ones before it. One refusal never stops the rest:

```json
{"results": [{"action_id": "...", "approved": true, "verdict": "allow", "reason": null, "required_roles": []},
             {"action_id": "...", "approved": false, "verdict": null, "reason": "..."}]}
```

#### `POST /v1/held/{action_id}/reject`

Approver token. Answers `403` with the decision object (`reason` `approval_rejected`).

### 5.4 Audit

All approver-only and scoped to the token's tenant.

| Endpoint | Returns |
|---|---|
| `GET /v1/audit?after=<seq>&limit=<n>` | Entries after sequence number `after`, oldest first (`limit` 1–1000, default 200). Each: `seq`, `at_us` (microseconds since 1970, UTC), `tenant`, `kind`, `payload` (masked at write time), `prev_hash`, `hash`. Poll with the last `seq` you saw. |
| `GET /v1/audit/verify` | `{"ok": true, "head": "...", "problems": []}`: recomputes the whole hash chain. |
| `GET /v1/audit/export?format=json\|csv` | A downloadable export that can be verified offline with `qedra audit verify-export`, without access to QEDRA. |

### 5.5 Policy drafts

Only when the operator enables drafting. Any approver token can list, read and reject drafts. **Approving** needs
the `policy_editor` role and is refused to the person who requested the draft (maker-checker). **Activating**
needs `policy_editor` and an already approved draft whose text still matches the approved hash; it does not
re-check who requested it, so the second person is the approver. Give drafting access only to approver tokens
that should see draft policies.

| Endpoint | Body | Effect |
|---|---|---|
| `GET /v1/drafts`, `GET /v1/drafts/{id}` | | List; one draft with its analysis report. |
| `POST /v1/drafts/{id}/approve` | `{"accept_findings": false}` | Approve. Set `accept_findings` to approve despite analysis findings. |
| `POST /v1/drafts/{id}/reject` | `{"reason": "..."}` | Reject. |
| `POST /v1/drafts/{id}/activate` | | Make the approved draft the live policy (audit-logged). |

### 5.6 Health

`GET /v1/health` → `{"status": "ok"}`. No token, not rate limited. Use it for load balancer checks.

---

## 6. Integration patterns

Pick one enforcement point per tool. All of them fail closed.

### 6.1 TypeScript SDK (`gateway/`, package `@qedra/guard`)

```ts
import { GuardClient, GuardDeniedError, GuardHeldError } from "@qedra/guard";

const guard = new GuardClient({
  baseUrl: "https://qedra.example.com/guard",
  token: process.env.QEDRA_AGENT_TOKEN!,
  timeoutMs: 10_000,
});

const d = await guard.check("transfer_funds", args, "payout-2026-12-19-0042");
if (d.verdict === "allow") {
  try {
    await paystack.transfer(args);
    await guard.reportExecution(d.actionId!, true);
  } catch (e) {
    await guard.reportExecution(d.actionId!, false, "provider error");
    throw e;
  }
} else if (d.verdict === "hold") {
  // tell the user it needs approval by d.requiredRoles; later, once approved:
  // const c = await guard.claim(d.actionId!); execute c.arguments; reportExecution(...)
} else {
  // denied: show d.reason; do not retry unchanged
}
```

`check` never throws for a refusal: an unreachable gateway, a timeout or a malformed answer comes back as a
`deny` decision with `status: 0` or the HTTP status.

Or wrap the function once with `guarded`, which checks, executes only on allow, reports the outcome and throws
`GuardHeldError`, `GuardDuplicateError` or `GuardDeniedError` otherwise:

```ts
import { guarded } from "@qedra/guard";

const transfer = guarded(guard, "transfer_funds", (a: TransferArgs) => paystack.transfer(a), {
  idempotencyKey: (a) => a.reference,
});
await transfer(args);
```

### 6.2 MCP proxy (`qedra-mcp-proxy`): no code changes to the agent

Runs any MCP server behind Guard over stdio. Every `tools/call` is checked first; only allowed calls reach the
real server.

```bash
QEDRA_GATEWAY_URL=https://qedra.example.com/guard \
QEDRA_GATEWAY_TOKEN=... \
QEDRA_IDEMPOTENCY_FIELDS=transfer_funds=reference \
QEDRA_UPSTREAM_ENV=PAYSTACK_SECRET_KEY \
  qedra-mcp-proxy -- node my-payments-mcp-server.js
```

| Variable | Meaning |
|---|---|
| `QEDRA_GATEWAY_URL`, `QEDRA_GATEWAY_TOKEN` | Guard base URL and an agent token (from the environment only, never arguments). |
| `QEDRA_IDEMPOTENCY_FIELDS` | `tool=argument` pairs: which argument is each tool's idempotency key. |
| `QEDRA_UPSTREAM_ENV` | Comma-separated variables passed to the upstream server. Nothing else is, and never a `QEDRA_*` variable. |

A held call is answered to the agent as "held for approval"; once approved, the agent calls the extra tool
`qedra_execute_approved` with the action id to run it exactly once.

### 6.3 Python decorator (in-process)

For Python services that run Guard in the same process (`GuardService`, no HTTP):

```python
from qedra.adapters.payments.decorator import GuardDeniedError, GuardHeldError, guarded


@guarded("transfer_funds", service=guard_service, caller=current_caller)
def transfer_funds(amount: str, currency: str, account_number: str, bank_code: str) -> dict:
    return paystack.initiate_transfer(...)


try:
    transfer_funds("250000.00", "NGN", "0123456789", "057")
except GuardHeldError as e:
    ...  # later, once approved: transfer_funds.execute_approved(e.action_id)
except GuardDeniedError as e:
    ...  # e.check.reason
```

The function runs only on allow, and its outcome is recorded automatically.

### 6.4 Describing your tools

Guard needs each tool's schema: an MCP `tools/list` result or an OpenAPI 3 document (`"tools"` in the Guard
config), plus an overlay saying which arguments are money, personal data or idempotency keys (`"overlay"`).
Policies are written in PLX (`docs/PLX.md`); `qedra policy check` and the REST API's `/v1/policy/analyses` find
gaps and conflicts before you activate one.

---

## 7. REST API reference

Long analyses run as jobs: submit, then poll. All endpoints need `QEDRA_API_TOKEN`.

### `POST /v1/scans`: Verify a Solidity project

```json
{"project": "vault", "test_paths": ["test/"], "invariant_runs": 512, "halmos_timeout_s": 600}
```

`project` is a folder under the server's project root (no uploads in v0.1). Optional: `fixture`, `test_paths`,
`invariant_runs` (1–100,000), `halmos_timeout_s` (up to 7,200), `fix` (a proposed patch to re-verify). Answer
`202 {"job": "<id>"}`.

### `POST /v1/policy/analyses`: analyse a PLX policy

```json
{"source": "policy payouts { ... }", "file": "payouts.plx", "tools": {"...": "..."}, "overlay": {"...": "..."}, "bound": 8}
```

`source` up to 200,000 chars; optional `tools`, `overlay`, `binding`, `facts`, `bound` (1–16). Answer `202`.

### `POST /v1/policy/parse`: fast syntax and type check

Same body. Answers at once: `{"ok": true, "errors": [], "policy": "payouts", "rules": 7, "goals": 2}` or
`{"ok": false, "errors": [{"line": 3, "column": 12, "message": "..."}]}`.

### Jobs

| Endpoint | Returns |
|---|---|
| `GET /v1/jobs?kind=scan` | Recent jobs (`id`, `kind`, `status`, `params`, `summary`, times). |
| `GET /v1/jobs/{id}` | One job: `status` is `queued`, `running`, `done` or `failed` (`error` says why). |
| `GET /v1/jobs/{id}/report?format=json\|md\|html\|sarif&index=0` | The report of a finished job. `409` until done. Policy reports: json, md or sarif. |
| `GET /v1/jobs/{id}/poc?index=0` | The Foundry test reproducing a finding (`QedraPoc.t.sol`), if any. |

```bash
JOB=$(curl -s -X POST https://qedra.example.com/rest/v1/scans -H "Authorization: Bearer $QEDRA_API_TOKEN" \
  -H "Content-Type: application/json" -d '{"project": "vault"}' | jq -r .job)
curl -s https://qedra.example.com/rest/v1/jobs/$JOB -H "Authorization: Bearer $QEDRA_API_TOKEN" | jq .status
curl -s "https://qedra.example.com/rest/v1/jobs/$JOB/report?format=sarif" -H "Authorization: Bearer $QEDRA_API_TOKEN" > qedra.sarif
```

For CI, the GitHub Action in this repository runs scans and uploads SARIF without calling the REST API directly.

### `GET /v1/health`

`{"status": "ok", "version": "0.0.1"}`. No token.

---

## Support

Report problems or security issues privately to the QEDRA team (see `SECURITY.md`). For integration help during a
pilot, contact your QEDRA representative.
