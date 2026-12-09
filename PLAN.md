# QEDRA — PLAN

## 1. Mission (restated)

QEDRA answers one question with machine-checked rigour: **"Can this action move money in a way it never should?"**
The action is a Solidity function (pre-deploy), an on-chain transaction an AI agent wants to sign, or a
bank/payment tool call an AI agent wants to make. Every answer is exactly one of:

| Outcome | Static (Verify / policy analysis) | Runtime (Guard) | Must carry |
|---|---|---|---|
| PROVEN / ALLOWED | solver / symbolic engine established it | deterministic rule evaluation allowed it | machine-readable `Scope` (bounds + assumptions) |
| VIOLATED / BLOCKED | concrete counterexample | rule that fired + its inputs | evidence that **replays** (Foundry test, sim trace, runtime replay) |
| UNKNOWN / HELD | timeout, unsupported, budget, bound | any error / missing fact / stale rate | typed reason; never shown as safe; fails closed |

One core (action model, PLX, Z3 analysis, evidence, runtime engine, audit log, LLM proposer) and three adapters
(EVM code → Verify; on-chain tx → Guard crypto; off-chain tool call → Guard fintech).
**The LLM proposes; the solver decides.** No LLM on the Guard decision path — enforced by an import-graph test (M7/M8).

## 2. Milestone order (confirmed as specified)

v0.1 (fundable demo) = M0–M9. v1.0 = M10–M13. M14 stretch.

| # | Milestone | Depends on | Checkpoint |
|---|---|---|---|
| M0 | Scaffold, CI, Docker sandbox, core models incl. Money | — | |
| M1 | Toolchain spike (Foundry, Halmos, Slither, solc-select, anvil, Z3) on 5 sample contracts | M0 | |
| M2 | Benchmark construction (licences, repro, frozen split) | M1 | ⏸ |
| M3 | PLX + runtime engine + audit log | M0 (can run in parallel with M2 while waiting on review) | |
| M4 | Z3 policy analysis | M3 | |
| M5 | EVM ingest + templates + checkers = baseline | M1, M2 | |
| M6 | LLM properties + economic attack search + repro + fix verification | M5 | ⏸ |
| M7 | Guard off-chain (schema import, MCP proxy, HTTP gateway, SDKs, mock bank) | M3, M4 | |
| M8 | Guard on-chain (decode, fork sim, post-state rules, signer wrapper) | M3, M1 | |
| M9 | API, dashboard, reports, GitHub Action, DEMO.md = v0.1 | M5–M8 | ⏸ |
| M10 | 2 payment-provider sandbox adapters (**user chooses** from PROVIDER_MEMO) | M7, v0.1 review | |
| M11 | LLM policy drafting from SOPs | M4 | |
| M12 | Held-out benchmark (hard gate) | all | ⏸ |
| M13 | Hardening, enterprise readiness, release | M12 | |
| M14 | (Stretch) Lean 4 PLX semantics | M3 | |

Rule for blocks: while waiting at the M2 checkpoint I will proceed with M3/M4 (they do not depend on the benchmark
split except for M4's *dev-policy* gate, which is measured once the split is approved).

## 3. Risks and unknowns (ranked)

1. **Specification problem (highest).** Economic-exploit recall depends on proposing the *right* property. Templates
   cover known shapes; LLM proposal is the lift. Mitigation: measure honestly against the M5 baseline; never claim
   recall we did not measure.
2. **False PROVEN.** Halmos/Foundry bounds (loop unrolling, call depth, symbolic storage, external calls) can make a
   "pass" meaningless. Mitigation: every PROVEN carries a `Scope` derived from the *actual tool flags used*; the bench
   harness decides inside/outside scope from `Scope` alone; when tool output is ambiguous → UNKNOWN.
3. **Z3 encoding of stateful aggregates (research).** Windows + sequences + rationals + ceilings can blow up.
   Mitigation: bounded unrolling to N actions with explicit `sequence_bound` UNKNOWN; spike in M4 (`spikes/plx-z3-aggregates.md`).
4. **Analyser/runtime semantic drift.** A loophole is only real if the runtime allows the sequence. Mitigation: one
   shared semantics module for conversion/rounding; every loophole is replayed through the runtime; differential
   tests (hypothesis) analyser-vs-runtime; Lean in M14.
5. **Toolchain fragility** (solc versions, Halmos releases, Slither IR gaps, fork drift). Mitigation: M1 spike,
   pinned versions, pinned fork blocks, `docs/TOOLCHAIN_LIMITS.md`.
6. **Benchmark licensing and reproducibility.** Many public exploit repos have unclear licences. Mitigation: manifest
   with stored-vs-fetched per case; user signs off (`bench/LICENSES.md`).
7. **LLM cost blow-up.** Mitigation: per-run ceilings, model tiering, response cache, `budget_exhausted` UNKNOWN.
8. **Fork simulation needs an RPC.** Mainnet-fork demos need an archive RPC endpoint (user-provided secret or a
   public endpoint). Mitigation: treasury demo runs on a *local* anvil chain with deployed mocks by default; mainnet
   fork is optional.
9. **Runtime latency** (p99 < 5 ms) with durable aggregate state. Mitigation: SQLite WAL + in-memory window index,
   measure from M3.
10. **Environment.** This build runs in an ephemeral cloud container with no git remote configured. Work must be pushed
    to a repository the user provides or it is lost when the container is reclaimed.

## 4. Decisions already needed from the user (not blocking M0)

- A git remote to push to (otherwise work is lost with the container).
- Licence for the repository (placeholder: proprietary/all rights reserved until chosen).
- Later: provider choice (after PROVIDER_MEMO, before M10), benchmark licence sign-off (M2), held-out budget (M9).

## 5. Architecture notes for M0

- `qedra/core/models/` — pydantic v2 frozen models: `Money`, `Asset`, `Rate`, `Action`, `Context`, `Scope`,
  `Verdict`, `Evidence`, `Decision`, `RuleRef`, `Invariant`. Validators enforce the honesty rules *by construction*:
  a PROVEN cannot be built without a `Scope`; a VIOLATED cannot be built without evidence; an UNKNOWN needs a typed
  reason; `Money` refuses floats and bools.
- `qedra/sandbox/` — Docker runner that *only* produces `--network none` (or an `--internal` network holding just a
  local fork node), read-only source mount, read-only rootfs, cap-drop ALL, no-new-privileges, pids/CPU/memory limits,
  wall-clock timeout with kill.
