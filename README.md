# QEDRA

**Can this action move money in a way it never should?**

QEDRA is one verification engine for money-moving code and for the AI agents that move money:

- **Qedra Verify:** proofs and runnable exploit tests for Solidity contracts, before deployment.
- **Qedra Guard:** a pre-execution firewall for AI agents that sign on-chain transactions or call bank and payment
  APIs. Every proposed action is checked against the owner's rules (PLX) before it runs.

Every answer is one of three:

1. **PROVEN / ALLOWED**: established by a solver, symbolic engine or deterministic rule evaluation, with a
   machine-readable scope (bounds and assumptions).
2. **VIOLATED / BLOCKED**: with a concrete counterexample that reproduces (a Foundry test, a simulated
   transaction trace, or the exact rule and inputs that block the call).
3. **UNKNOWN / HELD**: never presented as safe. At runtime, unknown means fail closed (hold for human approval).

The LLM proposes; the solver decides. No LLM is on Guard's runtime decision path.

> **Status: v0.1 demo (milestones M0–M9), pre-alpha.** The three demos below run on a mock bank and local chains.
> The LLM stage (M6) is built but has not been run on the benchmark, so every result shown comes from the template
> library and deterministic rules. Nothing here is ready to protect real funds. See `PROGRESS.md` and
> `bench/RESULTS.md` for measured numbers.

## Quickstart

Prerequisites: Python 3.12+ with [uv](https://docs.astral.sh/uv/), Docker, Node.js 22, and Foundry's `anvil`
(v1.10.1; only for the treasury demo). From a clean clone:

```bash
git clone https://github.com/Lushegs01/Qedra.git qedra && cd qedra
```

```bash
uv sync
```

```bash
docker build -f docker/analyser.Dockerfile -t qedra-analyser:dev .
```

```bash
cd gateway && npm ci && npm run build && cd ..
```

Then run the three demos (each checks its own expectations; exit code 0 means they all held). The scripted
walkthrough is `examples/DEMO.md`.

```bash
uv run python examples/vault-exploit/demo.py
```

```bash
uv run python examples/payout-agent/demo.py
```

```bash
uv run python examples/treasury-agent/demo.py
```

### Command line

```bash
uv run qedra scan examples/vault-exploit/project --fixture VaultFixture --test-path test/VaultFixture.t.sol --invariant-runs 8192 --halmos-timeout 60 --out qedra-report
```

```bash
uv run qedra policy check examples/payout-agent/naive.plx --tools examples/payout-agent/tools.json --overlay examples/payout-agent/overlay.json
```

Also: `qedra policy loopholes`, `qedra guard serve`, `qedra api serve`, `qedra bench <suite>`, `qedra sarif ...`.
`qedra policy draft` drafts a PLX policy from an SOP with the LLM (budget $0.50 by default), then parses, type-checks and analyses it; it never activates it. With `--database` it submits the draft to Guard, where a different `policy_editor` approves and activates it (`/v1/drafts/...`). `qedra prove` needs the LLM stage and says so instead of running.

### API and dashboard

```bash
QEDRA_API_TOKEN=<at least 16 characters> uv run qedra api serve --root . --database qedra-api.db
```

The Guard gateway is `qedra guard serve -c <config.json>` (see `examples/payout-agent/guard.json`). The dashboard
talks to both from its own server, so the tokens never reach the browser:

```bash
cd dashboard && npm ci && npm run build
```

```bash
QEDRA_DASHBOARD_USERS_FILE=users.json QEDRA_DASHBOARD_SECRET=... QEDRA_API_URL=http://127.0.0.1:8790 QEDRA_API_TOKEN=... QEDRA_GUARD_URL=http://127.0.0.1:8787 QEDRA_GUARD_TOKEN_AMAKA=... npm start
```

People sign in with their own user id and password, and each role (viewer, scanner, policy editor, approver,
auditor) unlocks its pages. Approvals go to Guard with the signed-in person's own approver token, so Guard records
who approved and applies maker-checker to them. The users file, password hashing (`npm run hash-password`) and roles
are described in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), which also covers TLS: the gateway and the API serve
HTTPS with `--tls-cert`/`--tls-key`, refuse plaintext on a non-local address, and the dashboard goes behind a
TLS-terminating proxy.

To run the whole stack on one VM (Caddy, Guard, the API, the dashboard and Postgres in Docker Compose), see
[docs/DEPLOY_AZURE.md](docs/DEPLOY_AZURE.md): an Azure Bicep template for the VM, `deploy/init.py` to generate
secrets, and `deploy/compose.yml`. [docs/DEPLOY_AWS.md](docs/DEPLOY_AWS.md) does the same on one AWS EC2
instance, and [docs/DEPLOY_GCP.md](docs/DEPLOY_GCP.md) on one Google Cloud VM. The Compose part works on any x86 Linux host with Docker;
[docs/RUN_ON_WINDOWS.md](docs/RUN_ON_WINDOWS.md) runs it on a Windows laptop (WSL 2) for demos.

### GitHub Action

`action.yml` is a composite Action: it scans Foundry projects and checks PLX policies on pull requests, posts a
summary comment, annotates the code, uploads SARIF to code scanning and fails the check on a reproduced finding.
`.github/workflows/qedra.yml` is a working example.

## What QEDRA does not cover

QEDRA's guarantees only reach as far as its inputs and stated scope. v1 does **not** protect against:

- **Wrong policies or wrong properties.** If your rules or properties express the wrong intent, QEDRA enforces or
  proves the wrong thing faithfully. A goal nobody wrote down cannot be checked.
- **Behaviour outside stated bounds** (call depth, loop iterations, sequence length, fork block and time windows
  beyond what each PROVEN states).
- **Compromised keys, signers, admin accounts or infrastructure**, including the host running Guard.
- **Trust in external data** (oracles, price feeds, payment-provider responses, beneficiary records) unless a rule
  checks it.
- **Transaction ordering / MEV, cross-chain and bridge message validity, governance attacks**, unless modelled.
- **Social engineering of human approvers.** An approved hold is executed.
- **Compiler and toolchain bugs** (solc, Halmos, Slither, Z3) beyond the caveats in `docs/TOOLCHAIN_LIMITS.md`.
- **Novel economic exploits** outside the template library and attack-search budget. Recall on these is measured
  and reported in `bench/RESULTS.md`, not promised.

## Licence

Proprietary and confidential; see `LICENSE` (D-018). Not open source.

## Resuming work in a fresh environment

Build sessions run in disposable containers. Everything that matters is pushed; `PROGRESS.md` says where the last
session stopped ("Next session starts at").

```bash
git clone https://github.com/Lushegs01/Qedra.git qedra && cd qedra && git config core.hooksPath scripts/hooks && uv sync
```

The `pre-push` hook refuses a push that would commit unvetted third-party benchmark code or `.env` files.

## Development

Requires Python 3.12+, [uv](https://docs.astral.sh/uv/) and Docker.

```bash
uv sync
```

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q
```

The sandbox integration tests need a running Docker daemon and fail (they do not skip) without one. Set
`QEDRA_SKIP_SANDBOX=1` to skip them explicitly.

Build the analyser image (behind a TLS-intercepting proxy, add `--secret id=extra_ca,src=<ca.crt>`):

```bash
docker build -f docker/analyser.Dockerfile -t qedra-analyser:dev .
```

## Repository map

See `PLAN.md` for the milestone plan, `PROGRESS.md` for gate evidence, `DECISIONS.md` for design choices and
`SECURITY.md` for the sandbox and data-handling model. The public landing page is a static site in `site/`.

For integrators and buyers:

- [docs/API.md](docs/API.md): the Guard gateway and REST API reference, with SDK, MCP proxy and decorator examples.
- [docs/SECURITY_OVERVIEW.md](docs/SECURITY_OVERVIEW.md): the security overview and answers to standard vendor
  security questionnaires.
- [docs/policies/](docs/policies/README.md): information security policy templates mapped to SOC 2 and
  ISO 27001 (drafts, to be adopted by the company).
