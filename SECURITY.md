# SECURITY

Status: M0. This document grows with each milestone. Report vulnerabilities privately to the repository owner.

## Analysis sandbox (implemented, M0)

Untrusted code (analysed Solidity repositories, their build scripts and generated tests) runs only through
`qedra/sandbox/docker.py`:

| Control | How | Tested by |
|---|---|---|
| No network | `--network none`; the only alternative is an existing `--internal` Docker network (verified before every run) for a local fork node. Host/bridge networks cannot be expressed in the API. | `test_no_network` (only `lo` exists; TCP and DNS fail), `test_fork_network_has_no_egress`, plus a positive control showing the same probe *does* connect outside the sandbox |
| Read-only source | The repository is copied by `stage_source()` and the copy is bind-mounted read-only at `/src`. Symlinks are copied, never followed; setuid bits are dropped. | `test_source_is_read_only_and_runs_unprivileged`, `test_stage_source_does_not_follow_symlinks` |
| Read-only root FS | `--read-only` with a size-limited `/tmp` tmpfs (`nosuid,nodev`) | same |
| Least privilege | `--cap-drop ALL`, `--security-opt no-new-privileges`, UID 65534, `--ipc none` | same + `test_isolation_flags_always_present` |
| Resource limits | `--cpus`, `--memory` = `--memory-swap` (no swap), `--pids-limit`, wall-clock timeout with `docker kill` | `test_memory_limit_enforced`, `test_pids_limit_enforced`, `test_timeout_kills` |

Known limits: Docker is not a hard security boundary against kernel exploits. For hostile multi-tenant use, run
the analyser under gVisor (`--runtime runsc`) or in a dedicated VM. This is a planned hardening item (M13).

**Who holds the Docker socket.** Starting sandboxes needs the Docker daemon, which is root-equivalent on its host.
With `qedra api serve --external-worker` (the Compose stack's setting) the REST API only records scan jobs in its
database and has no Docker access; `qedra api worker`, which listens on no port and is reachable by nothing, claims
the jobs and starts the sandboxes. A compromise of the internet-facing API therefore does not reach the Docker
daemon. Without the flag, the API runs jobs itself and needs the socket.

## Data handling (rules; enforced as each component lands)

- Secrets only via environment variables; `.env*` is gitignored. Secrets, account numbers and full card data are
  never logged; personal data is masked in logs and the audit log.
- Customer code and payment data go to no third party except the configured LLM provider, which is configurable,
  including a local model. Guard's runtime decisions never call an LLM.
- Development uses only official sandbox/test environments of payment providers. No live money.

## LLM stages of Verify (implemented, M6)

- **What is sent.** The project's own Solidity sources (not `lib/`, not tests) and a reduced view of the fixture
  (declarations and `setUp`), plus QEDRA's prompts. Nothing else from the machine. The provider is chosen by
  configuration: the Anthropic API by default (`ANTHROPIC_API_KEY`), or any OpenAI-compatible endpoint, including a
  local model (`QEDRA_LLM_BASE_URL`, `QEDRA_LLM_API_KEY`). Keys come only from the environment and are never logged.
- **Local response cache.** Replies are cached in SQLite at `QEDRA_LLM_CACHE` (default `~/.cache/qedra/llm.sqlite`),
  keyed by prompt version and input hash. The cache stores the model's replies (generated Solidity and text), not
  the sources; treat it as containing customer-derived data, and delete it with the project if required.
- **Model-written code.** It runs only in the analysis sandbox (no network, read-only source, resource limits). It
  passes a lexical guard first (no cheatcodes, assembly, address literals). The guard is defence in depth, not an
  isolation boundary: Foundry exposes cheatcodes to every contract (TOOLCHAIN_LIMITS V-1). A finding counts only when
  a generated Foundry test reproduces it.
- **Budgets.** Every scan has a hard cost ceiling (default $2); a call that might exceed it is not made, and the
  affected stage ends as UNKNOWN `budget_exhausted`.

## Guard for off-chain tool calls (implemented, M7)

- **No LLM on the decision path.** Guard's decision modules (`qedra/core/runtime`, `qedra/core/plx`,
  `qedra/adapters/payments`, and `gateway/`) never import `qedra/core/llm`, checked by an import-graph test that
  also follows imports inside functions; a test with every LLM entry point replaced by a counter shows zero calls
  across allowed, denied and held decisions.
- **Fail closed.** Every non-allow outcome stops the call: the Python decorator raises, the gateway answers a
  `deny` body on any error, and the TypeScript proxy and SDK forward a call only on a well-formed HTTP 200 `allow`.
  Calls that cannot be represented (e.g. a float amount) and facts that cannot be loaded are denied and audited.
- **Identity.** Gateway callers are identified only by bearer tokens configured on the server (stored as SHA-256
  digests, compared in constant time); request bodies cannot carry a user, role or approval (extra fields are
  rejected). Agents cannot approve; approvers cannot propose calls; only the proposing agent can release a held call.
  Tokens are read from environment variables named in the config, never from the config file or command line.
- **Exactly once.** A held call keeps its arguments in the customer's database (never logged) and is claimed
  atomically after approval; it executes at most once, and Guard never retries a money-moving call.
- **Proxy environment.** The MCP proxy starts the upstream server with the MCP SDK's minimal environment plus only
  the variables named in `QEDRA_UPSTREAM_ENV`; it refuses to pass any `QEDRA_*` variable (its gateway token).
- **Network.** `qedra guard serve` and `qedra api serve` bind to 127.0.0.1 by default. On any other address they
  serve TLS 1.2+ themselves (`--tls-cert`/`--tls-key`) or refuse to start, unless the operator states that a
  TLS-terminating proxy is the only route to them (`--behind-tls-proxy`). See docs/DEPLOYMENT.md. The mock bank
  binds to 127.0.0.1 only, has no authentication and is for demos only.
- **Rate limits (M13).** The gateway limits each token (default 20 requests/s, bursts of 60) and, for requests
  without a valid token, each client address (2/s, bursts of 10). `X-Forwarded-For` is believed only from networks
  listed as trusted proxies. A refused request gets 429 and is never decided or recorded. Limits are in memory and
  per process unless shared through the database (Guard `"shared": true`, API `--shared-rate-limit`). The REST API limits its token (10/s, bursts of 30), addresses without a valid token (2/s), new
  jobs (one every 5 s, bursts of 10) and refuses new jobs while 20 are pending. See docs/DEPLOYMENT.md.
- **Dashboard.** People sign in with a user id and password (scrypt, N=2^15); sessions are 8-hour HMAC-signed
  `HttpOnly`, `SameSite=Strict`, `Secure` cookies. Every page and proxied call checks the user's role on the server;
  state-changing requests must come from the dashboard's own origin. Guard calls carry the signed-in person's own
  approver token, so the dashboard holds no shared approver identity. Five failed sign-ins lock a user id for 15
  minutes. A misconfigured users file or secret signs nobody in. Password users can have a TOTP second factor
  (compulsory for all with `QEDRA_DASHBOARD_REQUIRE_TOTP=1`; each code works once). Single sign-on is OpenID
  Connect (code flow with PKCE; the ID token's signature, issuer, audience, expiry and nonce are checked, and with
  `QEDRA_DASHBOARD_OIDC_REQUIRE_MFA=1` the provider must report a second factor). The users file still decides who
  is a user and which roles they hold: nobody is created from a provider identity.

- **Audit export and retention (M13).** Exports hold payloads exactly as stored, which were masked when written;
  exporting never unmasks. A tenant's approver can export only that tenant's (and tenant-wide) entries. Audit
  pruning refuses to run on a chain that does not verify, writes the export with `fsync` and an atomic rename,
  never overwrites an earlier export, reads it back and verifies it before deleting anything, and re-checks under
  the decision lock that the log did not change meanwhile. Keeping the export files safe (integrity and
  retention) is the customer's responsibility once they leave Guard's database.
- **Audit anchors (M13).** The hash chain alone cannot detect someone with database write access rewriting the
  whole log consistently. `qedra audit anchor` copies the head to a self-chained file the database cannot reach
  (in Compose, only the `anchor` job mounts it); `qedra audit check-anchors` reports any anchored entry that
  changed or disappeared. Root on the host can edit that file too, so copy it off the host. See docs/DEPLOYMENT.md.

## Guard for on-chain transactions (implemented, M8)

- **Nothing is signed before an ALLOW.** `GuardedSigner` wraps the agent's wallet (any function that signs and
  broadcasts). A DENY returns the reason and the simulated trace; a HOLD returns the action id; an approved hold is
  re-simulated at the current head before it is signed. Only the exact transaction that was decided is signed.
- **Simulation is local and isolated.** Each check resets a local anvil fork node to the pinned block and mines one
  block holding only the proposed transaction, from the impersonated sender. The fork is never broadcast. The RPC
  client never goes through an environment proxy, so no proxy sees proposed transactions.
- **Fail closed.** A fork that is not at the pinned block (hash mismatch), a chain id or nonce mismatch, an
  unreachable node or an undecodable answer deny the transaction (`simulation_failed`); a revert denies it
  (`simulation_reverted`); an invariant that cannot be evaluated holds it. Decisions older than `max_block_lag`
  blocks are not signed; a failed send is never retried automatically.
- **No LLM on the decision path.** `qedra/adapters/evm_tx/` is in the import-graph check, and the treasury demo runs
  with every LLM entry point replaced by a failing counter.
- **Not covered** (spec 2A): ordering and MEV between the check and inclusion, compromised signer keys, and the
  correctness of the registered invariants themselves. Forking a real network needs an archive RPC endpoint the
  owner provides; the v0.1 demo uses only local nodes.

## Scope of guarantees

See "What QEDRA does not cover" in `README.md`; it is part of the product definition.
