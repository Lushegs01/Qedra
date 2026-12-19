# Deploying QEDRA (self-hosted)

QEDRA runs in your environment. This page covers what to put in front of it and how to run it so that bearer
tokens, payment data and approvals never cross a network unencrypted. It is guidance, not a certification (see
COMPLIANCE.md).

## The pieces

| Process | Default address | Carries | Who talks to it |
|---|---|---|---|
| `qedra guard serve` (Guard gateway) | 127.0.0.1:8787 | agent and approver bearer tokens, tool-call arguments (payment data) | MCP proxy, SDKs, agents, the dashboard server |
| `qedra api serve` (REST API) | 127.0.0.1:8790 | API token, scan and policy jobs | CI, the dashboard server |
| dashboard (`npm start` in `dashboard/`) | 127.0.0.1:3000 | user passwords at sign-in, session cookies | people, in a browser |
| `qedra mock-bank serve` | 127.0.0.1 only | nothing real | demos and tests only; never deploy it |

## TLS

Every one of these must be reached over TLS (1.2 or newer) as soon as it is reached from anywhere but the same
machine. You have two options for the gateway and the API, and one for the dashboard.

### Option A: the gateway and the API serve TLS themselves

```bash
qedra guard serve -c guard.json --host 0.0.0.0 --port 8787 --tls-cert /etc/qedra/guard.crt --tls-key /etc/qedra/guard.key
```

```bash
qedra api serve --root /srv/projects --database postgresql+psycopg://qedra@db/qedra --host 0.0.0.0 --tls-cert /etc/qedra/api.crt --tls-key /etc/qedra/api.key
```

- `--tls-cert` is the PEM certificate chain (leaf first), `--tls-key` its PEM private key. Give both or neither.
- The server refuses TLS older than 1.2 (tested: a client limited to TLS 1.1 cannot connect, and plain HTTP to the
  same port gets no answer).
- Keep the key readable only by the service user (`chmod 600`). Restart to pick up a renewed certificate.

### Option B: a TLS-terminating reverse proxy in front

Run QEDRA on plain HTTP on a private address and let the proxy terminate TLS. Because QEDRA cannot see whether a
proxy exists, it **refuses to start on a non-loopback address without TLS** unless you say so explicitly:

```bash
qedra guard serve -c guard.json --host 10.0.0.5 --port 8787 --behind-tls-proxy
```

Only pass `--behind-tls-proxy` when the proxy is the only thing that can reach that port (a firewall rule or a
private network). With it, the server reads `X-Forwarded-*` headers from proxies at the addresses uvicorn trusts
(`FORWARDED_ALLOW_IPS`, default 127.0.0.1); QEDRA never uses them for authorization, which is by bearer token only.

Caddy (automatic certificates, TLS 1.2+ by default):

```
guard.example.com {
    reverse_proxy 10.0.0.5:8787
}
qedra.example.com {
    reverse_proxy 10.0.0.6:3000
}
```

nginx:

```
server {
    listen 443 ssl;
    server_name guard.example.com;
    ssl_certificate     /etc/ssl/guard.crt;
    ssl_certificate_key /etc/ssl/guard.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 1m;
    location / {
        proxy_pass http://10.0.0.5:8787;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
    }
}
```

### The dashboard

`next start` does not serve TLS, so the dashboard always goes behind a TLS-terminating proxy (Option B) once anyone
reaches it from another machine. Its session cookie is marked `Secure`, so browsers only send it over HTTPS (or to
`localhost`). Do not set `QEDRA_DASHBOARD_COOKIE_INSECURE=1` outside local development.

The proxy must pass the original `Host` header (Caddy does by default; nginx needs `proxy_set_header Host $host`):
the dashboard refuses state-changing requests whose `Origin` does not match the `Host` they were sent to.

### Clients

- Agents, the MCP proxy and the SDKs: point `QEDRA_GUARD_URL` at `https://...`. Use a certificate your clients
  already trust; do not disable verification to work around a private CA, add the CA to the client's trust store.
- The dashboard server's calls to the gateway and the API (`QEDRA_GUARD_URL`, `QEDRA_API_URL`) should also be
  `https://` unless all three run on one host.

## Dashboard sign-in and roles

The dashboard signs people in itself. Configure it with:

| Variable | Meaning |
|---|---|
| `QEDRA_DASHBOARD_USERS_FILE` | path to the users file (below); re-read when it changes |
| `QEDRA_DASHBOARD_SECRET` | at least 32 random bytes; signs session cookies. Changing it signs everyone out |
| `QEDRA_API_URL`, `QEDRA_API_TOKEN` | the REST API and its token (shared by all users; access is limited by role) |
| `QEDRA_GUARD_URL` | the Guard gateway |
| one variable per approver or auditor | that person's own Guard approver token, named in the users file |
| `QEDRA_SITE_URL` | optional: your public website (http or https); the sign-in page then shows a "Back to website" link |
| `QEDRA_DASHBOARD_ACCOUNTS_FILE` | optional: a file the dashboard may write, in a directory it may write; turns on self-service sign-up and reset links (below) |
| `QEDRA_DASHBOARD_URL` | optional: the dashboard's public address, used in reset links (default: the address the admin is using) |
| `QEDRA_DASHBOARD_DATABASE_URL` | optional, required for more than one dashboard instance: a Postgres URL (`postgres://user:password@host:5432/db`). Failed-login counters, used two-factor codes and signed-out sessions are kept there (tables `dashboard_*`, created on first use), so they hold across instances and restarts. Unset, they are kept in memory per process |

Users file (`users.json`; keep it readable only by the dashboard's service user):

```json
{"users": [
  {"id": "amaka", "name": "Amaka Obi", "roles": ["viewer", "approver", "auditor"],
   "password": "scrypt$32768$8$1$...", "guard_token_env": "QEDRA_GUARD_TOKEN_AMAKA"},
  {"id": "kemi", "name": "Kemi Ade", "roles": ["viewer", "scanner", "policy_editor"], "password": "scrypt$32768$8$1$..."}
]}
```

Make a password hash with `cd dashboard && npm run hash-password` (it reads the password from standard input, never
from the command line). Passwords must be at least 12 characters.

| Role | Can |
|---|---|
| `viewer` | see the overview, scan jobs and reports, download PoCs |
| `scanner` | start scans |
| `policy_editor` | use the policy editor (parse, consistency and loophole analysis) |
| `approver` | see the approvals inbox, approve and reject held calls (one at a time or in bulk) |
| `auditor` | see the decision feed and the audit log, run the tamper check, export the log |
| `admin` | approve self-service sign-ups, change their roles, disable them and issue password reset links (Accounts page); honoured only from the users file |

How the pieces enforce this:

- Each page and each proxied backend call checks the signed-in user's role on the server; the navigation only shows
  what the roles allow. Anything not on the proxy's allowlist is refused for everyone.
- Guard calls go out with **the signed-in person's own Guard token** (`guard_token_env`). Guard therefore records the
  real approver in its audit log and applies maker-checker to that person; the dashboard holds no shared approver
  identity. Give each approver a separate principal in the Guard config with only the roles they hold
  (e.g. `finance_lead`). An auditor needs a Guard approver principal too, because Guard serves its audit log only to
  approver tokens; give an auditor-only person a principal whose roles no policy requires.
- Sessions last 8 hours, in an `HttpOnly`, `SameSite=Strict`, `Secure` cookie signed with HMAC-SHA256. Removing a
  user or a role from the users file takes effect on their next request. To end every session at once, change
  `QEDRA_DASHBOARD_SECRET`.
- Five sign-in attempts for one user id within 15 minutes without a success lock that id until the 15 minutes are
  up. Each attempt is counted before the password is checked, in one atomic step, so a burst of simultaneous
  guesses gets five tries in all. The counter is in Postgres with `QEDRA_DASHBOARD_DATABASE_URL` (shared by every
  instance), otherwise in memory per dashboard process.
- Every session cookie carries a session id that signing out revokes. Cookies from older
  versions, which had no session id, are refused, so after upgrading everyone signs in once more.
- Sign-ins and failures are logged to the dashboard's standard output (user id only, never the password).

### Self-service sign-up and password reset

With `QEDRA_DASHBOARD_ACCOUNTS_FILE` set, the sign-in page links to **Create one**: anyone who can reach the
dashboard can request an account with a name, a user id and a password. Nobody gets in on their own:

- A new account is **pending** and cannot sign in until someone with the `admin` role approves it on the
  **Accounts** page and picks its roles. Rejecting removes it.
- Self-service accounts can hold only `viewer`, `scanner` and `policy_editor`. Approvers and auditors act in Guard
  with their own Guard token, which only the users file can name, and `admin` counts only from the users file. So no
  dashboard action can make someone an approver or an admin; those people stay in the users file.
- An id in the users file cannot be signed up for. If the accounts file somehow holds the same id, the users file
  wins and the Accounts page marks the other entry as ignored.
- Approving, changing roles, disabling and resetting a password each end that account's earlier sessions at once.
- Limits: 20 sign-up requests an hour and at most 100 pending accounts; past either, the form says to try later.
  Both are in memory, per dashboard process, like the sign-in lockout.

**Password reset** is by a one-time link an admin issues, because the dashboard sends no email (no new providers).
On the Accounts page, **Reset link** shows a link once; send it to the person privately. It works once, expires
after 30 minutes, and a newer link replaces an older one. The accounts file keeps only the link's SHA-256. People in
the users file still have their password changed there (`npm run hash-password`), because a dashboard admin must not
be able to take over an approver's account.

From a shell, for example before anyone has the `admin` role:

```bash
cd dashboard
export QEDRA_DASHBOARD_ACCOUNTS_FILE=/path/to/accounts.json
npm run accounts -- list
npm run accounts -- approve ada.obi viewer,scanner
npm run accounts -- reset-link ada.obi https://qedra.example.com
npm run accounts -- disable ada.obi
```

Prefer the Accounts page while the dashboard runs: the tool and the dashboard each replace the file whole, so two
changes at the same instant can lose one.

The accounts file holds scrypt password hashes: keep it, like the users file, readable only by the dashboard's
service user (the dashboard writes it with mode 0600). With `QEDRA_DASHBOARD_REQUIRE_TOTP=1`, self-service accounts
cannot sign in, because they have no way to enrol a two-factor code yet. Sign-ups, approvals, resets and refusals are
logged to the dashboard's standard output.

In the one-VM deployment (`deploy/compose.yml`) the file is `${QEDRA_DATA}/dashboard/accounts.json`, and
`deploy/init.py` creates that directory for the dashboard user and gives the first user the `admin` role. On a
deployment made before this, run `sudo install -d -o 1000 -g 1000 -m 700 "$QEDRA_DATA/dashboard"` and add `"admin"`
to your own roles in `deploy/config/users.json`. To turn sign-up off, remove `QEDRA_DASHBOARD_ACCOUNTS_FILE` from the
dashboard's environment.

### Two-factor codes (TOTP)

A password user can also have a six-digit authenticator-app code (RFC 6238: SHA-1, 30-second steps, one step of
clock drift either way). To enrol someone:

1. `cd dashboard && npm run totp-secret -- amaka` prints a `totp_secret` and an `otpauth://` URI.
2. Put the secret in that person's entry in the users file: `"totp_secret": "JBSW..."`.
3. Give them the URI privately to add to their authenticator app (or show it as a QR code on a trusted machine).
   The secret is a credential: keep it out of chat, tickets and the repository.

Set `QEDRA_DASHBOARD_REQUIRE_TOTP=1` to make the code compulsory for every password user; anyone not yet enrolled
then cannot sign in with a password (the server log says why; the page only says "invalid"). A code is accepted
once per user: a reused code, or an older one after a newer one, is refused. A wrong code counts as a failed
sign-in for the lockout. The replay record is kept with the lockout counter (Postgres or memory, as above).

### Single sign-on (OpenID Connect)

The dashboard can also sign people in through your identity provider (Microsoft Entra ID, Google Workspace, Okta,
Keycloak and others that speak OpenID Connect). Register the dashboard there as a confidential web client with the
redirect URI `https://<your host>/auth/sso/callback`, then set:

| Variable | Meaning |
|---|---|
| `QEDRA_DASHBOARD_OIDC_ISSUER` | the provider's issuer URL (`https://`); discovery is read from `<issuer>/.well-known/openid-configuration` |
| `QEDRA_DASHBOARD_OIDC_CLIENT_ID`, `QEDRA_DASHBOARD_OIDC_CLIENT_SECRET` | the client registration |
| `QEDRA_DASHBOARD_OIDC_REDIRECT_URI` | exactly the registered redirect URI |
| `QEDRA_DASHBOARD_OIDC_SCOPES` | optional, default `openid email profile` |
| `QEDRA_DASHBOARD_OIDC_REQUIRE_MFA` | `1` to accept only sign-ins where the provider reports a second factor in the ID token's `amr` claim (`mfa`, `otp`, `hwk`, `swk`, `sms`, `fpt`, ...). Check that your provider sends `amr` before turning this on |
| `QEDRA_DASHBOARD_OIDC_LABEL` | optional button text after "Sign in with" |

All four required variables or none: a partial configuration turns SSO off and logs the error. With Docker Compose,
put them in `deploy/.env`. The login page then shows a "Sign in with ..." button next to the password form.

The provider says who someone is; the users file still says whether they are a dashboard user and what they may do.
Nobody is created automatically. Map a person by provider subject (preferred, it never changes) or by email:

```json
{"id": "tunde", "roles": ["viewer", "approver"], "sso_subject": "00u1abcd...", "guard_token_env": "QEDRA_GUARD_TOKEN_TUNDE"},
{"id": "kemi", "roles": ["viewer", "scanner"], "sso_email": "kemi@example.com"}
```

An email mapping is used only when the provider marks the email as verified (`email_verified: true`). An SSO-only
user needs no `password`; a user with both can sign in either way. An unknown identity is refused and logged with
its subject so you can add it.

What the dashboard checks: authorization code flow with PKCE (S256) as a confidential client; `state` and `nonce`
in a signed, 10-minute, `HttpOnly` cookie scoped to `/auth/sso`; the ID token's signature against the provider's
published keys (RS256/384/512 or ES256/384 only, keys refetched once if the key id is new), issuer, audience (and
`azp` when there are several audiences), expiry and issue time with 60 s of clock skew, and nonce. Any failure
returns to the login page with nothing signed in. A successful sign-in starts the same 8-hour session as a
password sign-in.

Limits: users-file people are managed by editing the users file (self-service accounts are managed on the Accounts page); no single logout (signing out of the dashboard does
not sign you out of the provider, and vice versa); provider sessions ended early still leave the dashboard session
running until it expires, so remove the user from the users file to cut access at once.

## Database

The API's job store is `--database` (a SQLite file by default). The Guard store is the Guard config's `database`
field, which defaults to **in-memory**: fine for demos, but velocity windows, idempotency keys, held approvals and
the audit log are then lost on restart. In production set it to a SQLite file on durable storage, or, for more than
one Guard instance, to Postgres:

```bash
uv sync --extra postgres
```

and a `postgresql+psycopg://user@host/db` URL. Every Guard decision takes a transaction-scoped Postgres advisory
lock, so decisions from several Guard processes sharing one database are serialized exactly as SQLite serializes
them; two instances racing split payments cannot jointly exceed a limit (tested on Postgres 17 in CI). Give the
QEDRA database user rights on its own schema only, and connect over TLS (`?sslmode=verify-full`) when the database
is on another host.

## Rate limiting

Guard's gateway limits requests itself (on by default). Each token gets 20 requests a second with bursts of 60.
Requests without a valid token (none, or an unknown one) are limited per client address to 2 a second with bursts
of 10, which also slows token guessing. `/v1/health` is exempt. A refused request gets `429`, a `Retry-After`
header and a `deny` body; it is never decided, recorded or counted in a policy aggregate, and every QEDRA client
treats it as "do not execute". Change the numbers in the Guard config:

```json
"rate_limit": {
  "per_token":   {"per_second": 20, "burst": 60},
  "per_address": {"per_second": 2,  "burst": 10},
  "trusted_proxies": ["127.0.0.1/32", "::1/128"]
}
```

- **Behind a proxy**, every request arrives from the proxy's address. List the proxy's network in
  `trusted_proxies` so the gateway limits by the client address the proxy puts in `X-Forwarded-For` (the last hop
  that is not itself trusted). Never list a network that clients can reach the gateway from directly: they could
  then choose their own address. `deploy/init.py` trusts the private ranges, because in the Compose stack Guard's
  port is reachable only on the internal network, behind Caddy, which replaces any `X-Forwarded-For` a client sends.
- **Limits are per process unless shared.** By default several Guard processes behind one address each allow the
  configured rate, and a restart refills the buckets. With `"shared": true` the buckets live in the Guard database
  (table `qedra_rate_buckets`), so every process using it draws from the same ones; each request then costs one
  small database statement. Turn it on whenever more than one gateway serves the same tokens.
- **`"enabled": false`** turns them off; do that only when a proxy in front limits instead.

The REST API (`qedra api serve`) limits requests too (on by default):

- its token: 10 requests a second, bursts of 30 (the dashboard calls the API with this one token for everyone);
- requests without a valid token, per client address: 2 a second, bursts of 10;
- new scan and policy-analysis jobs: one every 5 seconds, bursts of 10, and none while 20 jobs are queued or
  running (`429` with `queue_full` and `Retry-After: 60`). A refused submission creates no job.

`/v1/health` is exempt. Behind a proxy, pass `--trusted-proxy <network>` (repeatable) as for Guard's
`trusted_proxies`; the Compose stack trusts the private ranges. `--no-rate-limit` turns the limits off, only for a
proxy that limits in front. `--shared-rate-limit` keeps the API's buckets in its `--database`, shared by every API
process using it (as Guard's `"shared": true`).

### Several instances

To run more than one copy of each service behind a load balancer: point every Guard at the same Postgres with
`"rate_limit": {"shared": true}`, start every API with the same Postgres `--database` and `--shared-rate-limit`,
and give every dashboard the same `QEDRA_DASHBOARD_SECRET` and `QEDRA_DASHBOARD_DATABASE_URL`. Signing out then
ends the session on every instance, and lockouts and two-factor replay refusal hold across them. Self-service
sign-up counts (20 an hour) are still per dashboard instance.

## Metrics (Prometheus)

Guard's gateway and the REST API each serve `GET /metrics` in the Prometheus text format when
`QEDRA_METRICS_TOKEN` (at least 16 characters) is set in their environment; without it `/metrics` answers 404.
Scrape with that token as a bearer token, from the internal network: the Compose stack's Caddy refuses
`/guard/metrics` and `/rest/metrics` from outside.

```yaml
scrape_configs:
  - job_name: qedra-guard
    authorization: {credentials: <QEDRA_METRICS_TOKEN>}
    static_configs: [{targets: ["guard:8787"]}]
  - job_name: qedra-api
    authorization: {credentials: <QEDRA_METRICS_TOKEN>}
    static_configs: [{targets: ["api:8790"]}]
```

| Metric | Meaning |
|---|---|
| `qedra_guard_decisions_total{verdict}` | tool calls decided: `allow`, `deny`, `hold`, `duplicate` |
| `qedra_{guard,api}_http_requests_total{route,method,status}` | requests answered (route templates, never raw paths) |
| `qedra_{guard,api}_http_request_seconds` | answer time histogram per route |
| `qedra_{guard,api}_rate_limited_total`, `qedra_{guard,api}_errors_total` | 429s and internal errors |
| `qedra_api_jobs_submitted_total{kind}`, `qedra_api_jobs_pending` | scan and analysis jobs |
| `qedra_build_info{version}` | the running version |

Labels never carry amounts, account numbers, names, ids or tokens. Useful alerts: any `errors_total` increase, a
jump in `decisions_total{verdict="deny"}` (an agent misbehaving or a policy change), p99 of
`qedra_guard_http_request_seconds{route="/v1/check"}` above your budget, and `up == 0`.

## Audit export, anchoring and retention

Export the audit log with `qedra audit export --database <url> --format json|csv --out <file>`; anyone can check
an export with `qedra audit verify-export <file>`, without access to the database. Approvers can download their
tenant's entries from the gateway (`GET /v1/audit/export?format=json|csv`).

The hash chain detects a partly edited, reordered or deleted log. Someone who can write to the database could
instead rewrite the whole chain consistently. **Anchors** detect that:

```bash
qedra audit anchor        --database <url> --file /anchors/audit-anchors.jsonl   # on a schedule, e.g. hourly
qedra audit check-anchors --database <url> --file /anchors/audit-anchors.jsonl   # exit 1 if anything is off
```

`anchor` appends the log's current head (sequence number and hash) to the file, skipping it when nothing changed.
`check-anchors` confirms the database still holds every anchored entry with the same hash, and also re-checks the
chain: a rewrite changes those hashes, a truncation removes the entries. Each anchor line carries the hash of the
line before it, so an edited or removed anchor is reported too, and `anchor` refuses to extend a file that does
not check out. Both read the database URL from `QEDRA_GUARD_DATABASE` if `--database` is not given.

The file only helps if the people and processes that can write to the database cannot write to it. In the Compose
stack the `anchor` job is the only service that mounts `audit-anchors/`; also copy the file off the VM regularly
(or point `--file` at storage the VM can append to but not rewrite), because someone with root on the VM can change
both. Anchors on entries that retention later prunes are reported as `pruned`: the retention export that removed
them names its own head and verifies that part.

Retention is set in the Guard config and applied by running `qedra guard retain -c guard.json` from your
scheduler (for example daily):

```json
"retention": {"actions_days": 90, "audit_days": 365, "audit_export_dir": "audit-exports"}
```

- `actions_days`: finished actions older than this are deleted. It is never applied below the longest aggregate
  window in any active policy + 24h (spec 5.4), because aggregates and idempotency keys need them; the command
  reports when it raised the setting. Held actions are never deleted. Unset: kept at that minimum.
- `audit_days`: audit entries older than this are written to a file in `audit_export_dir` (relative to the
  config), read back and verified, and only then deleted. An `audit_pruned` entry records the file name and its
  SHA-256, and the chain carries on from a checkpoint, so `verify` still passes. Unset: the audit log is kept
  forever. Keep the export files on storage with its own retention and integrity controls: once pruned, they are
  the only copy.
