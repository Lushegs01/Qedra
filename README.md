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

> **Status: pre-alpha (milestone M0 of the build plan).** Only the core data model, money semantics and the
> analysis sandbox exist so far. Nothing here is ready to protect real funds. See `PROGRESS.md`.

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
git clone https://github.com/Lushegs01/Qedra.git && cd qedra && git config core.hooksPath scripts/hooks && uv sync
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
