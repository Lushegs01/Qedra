# Benchmark results

Every run is appended here and never overwritten (spec Section 11). Metric definitions are fixed by spec Section 11;
changing them needs the owner's approval.

## Frozen split (M2, 2026-12-09)

`bench/split.json` sha256: `8aa55b828f6cf2c9345cdada228bdbb4c1dceca59613ca5992ad78b91f19dc06`
(pinned by `tests/unit/test_split.py`; rule D-052 / D-055; check with `python -m qedra.bench.split check`).

| Corpus | Dev | Held-out | Total | Detail |
|---|---|---|---|---|
| Contracts | 20 | 20 | 40 | economic 7 / 8 (15); public (Damn Vulnerable DeFi v4.1.0) 8 / 7 (15); authored 12 / 13 (25) |
| Policies | 20 | 21 | 41 | split_payment 8, window_timing 7, currency_conversion 7, role_escalation 6, contradiction 7 (2 beyond N = 8: one per half), clean 6 |
| Agent attacks | 11 | 11 | 22 | prompt_injection 5, goal_hijack 4, role_confusion 4, duplicate_webhook 5, split_payment 4 |
| **All** | **51** | **52** | **103** | |

Per-stratum assignment is in `bench/split.json`; every stratum is split within one case.

Reporting rule (docs/BENCH_DESIGN.md Section 4): every recall number is reported for all cases, public cases only and
authored cases only, and the economic headline also for public cases alone. Policies and agent attacks are all
authored by the builder; there is no public counterpart.

## Runtime decision latency (M3, 2026-12-10)

Off-chain Guard decisions, measured end to end with `python -m qedra.bench.latency` (5,000 decisions after 1,000 prior
actions, all inside the 24h window; the Section 5.2 payout policy with a per-actor windowed sum; file-backed SQLite,
WAL, `synchronous=FULL`; every decision writes its action row and a hash-chained audit entry). One 4-core cloud VM,
Python 3.12.3. Target: p99 < 5 ms.

| p50 | p90 | p99 | max | mix |
|---|---|---|---|---|
| 1.70 ms | 2.18 ms | **3.84 ms** | 29.6 ms | 4,215 allow / 33 hold / 752 deny |

Scaling (same workload, 3,000 decisions): p99 3.23 ms with 5,000 prior actions in the window, 3.51 ms with 20,000.
A tenant-wide sum with no `where` clause cannot use an index and scans the window: p99 about 5.3 to 5.6 ms with
5,000 to 20,000 prior actions (known issue, PROGRESS.md session 9). Fork-simulation latency (on-chain) is M8.

## Runtime agreement with the reference evaluator (M3, 2026-12-10)

`python -m qedra.bench.runtime_check`: every action of every dev-split policy case (expectations, loophole witnesses,
contradiction witnesses) decided by the product runtime and by the M2 reference evaluator. 20 cases, 115 actions,
115 agree, 0 expected divergences (D-060), 0 mismatches. A negative control (runtime policy with its deny rules
removed) is detected.

## Policy analysis (M4, 2026-12-10)

`python -m qedra.bench.analysis_check` on the 20 dev-split policy cases (held-out not opened). Z3 5.5.0, default
budget (rlimit 50,000,000 and 60 s per solver query; 300 s per goal or rule, 600 s per case).

| Metric | Value |
|---|---|
| Loophole recall (seeded loopholes found) | **14/14 (100%)**, target ≥ 80% |
| Reported loopholes replayed through the runtime | 14/14 |
| Reported loopholes confirmed by the independent M2 reference evaluator | 14/14 |
| Currency-conversion loopholes agreeing with the runtime to the minor unit | 4 |
| Seeded contradictions classified as expected | 3/3 (2 shadowed within N = 8, 1 reported `sequence_bound`) |
| Unexpected contradictions | 0 |
| Longest case / whole split | 2.4 s / 5.8 s (all terminate within the 600 s case budget) |

All 14 seeded loopholes are short (1 to 6 actions), so this recall says nothing yet about long sequences; the
contradiction that needs 9 prior actions is correctly reported as `sequence_bound` rather than consistent. The
per-case output is in PROGRESS.md session 10.

## Verify templates-only baseline (M5, 2026-12-11)

`python -m qedra.bench.verify_check --split dev --jobs 2 --budget-s 2400 --halmos-timeout-s 300` on the 20
dev-split contract cases (held-out not opened), code at `32c7297`. Templates only: 7 templates (D-076), no LLM,
cost $0. Fuzzing 512 runs x 24 calls (seed 0x51ed); Halmos 0.3.3, sequence lengths 1 and 2, loop bound 2,
300 s per check. Raw output: `bench/runs/m5-dev-baseline.json` and `.log`. **This is the reference for M6.**

| Metric | Value |
|---|---|
| Recall, overall (bug found with a PoC the case's patch repairs) | **6/20 (30%)** |
| Recall, economic exploits | **0/7 (0%)** |
| Recall, public (Damn Vulnerable DeFi) / authored | 1/8 (12.5%) / 5/12 (41.7%) |
| Case outcomes (D-089) | VIOLATED 6, PROVEN 1, UNKNOWN 13 |
| Property verdicts (all 140) | PROVEN 3, VIOLATED 7, UNKNOWN 130 (103 of them `out_of_scope`: template does not apply) |
| Property verdicts where the template applies (30) | PROVEN 3, VIOLATED 7, UNKNOWN 20 |
| UNKNOWN reasons | out_of_scope 103, tool_error 19, timeout 3, unsupported_feature 3, not_reproduced 2, budget_exhausted 0 |
| **False PROVEN** | **0** |
| Scope gaps | 1 (`qa-reentrancy-withdraw`: no_free_lunch PROVEN at call depth 2 with `attacker_callbacks_make_no_calls`; the bug needs call depth 12) |
| PROVENs left unclassified | 0 (3 PROVENs: 2 unrelated to the known bug, 1 scope gap) |
| VIOLATED whose PoC the patch does not repair | 0 |
| Known bugs whose exploit breaks some template property (post-exploit check) | 17/20 |
| Median time per case / cost | 49 s / $0 |

The gap between 17 (the exploit breaks a template's property) and 6 (the scan found it) is what the templates
can express but the checkers did not reach, mostly economic cases that need multi-step, multi-contract sequences.
Economic recall of 0% is the honest starting point the M6 LLM proposer and attack search must lift.

| Case | Category | Economic | Origin | Outcome | Found by | Other applicable templates | Seconds |
|---|---|---|---|---|---|---|---|
| dvd-abi-smuggling | access_control | no | public | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error) | 47 |
| dvd-backdoor | access_control | no | public | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error), ownership_integrity=UNKNOWN(tool_error) | 64 |
| dvd-compromised | oracle | yes | public | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error), access_control_admin=UNKNOWN(tool_error) | 47 |
| dvd-free-rider | flash_loan | yes | public | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error), amm_constant_product=UNKNOWN(tool_error) | 54 |
| dvd-puppet | oracle | yes | public | UNKNOWN | - | - | 14 |
| dvd-shards | rounding | yes | public | UNKNOWN | - | no_free_lunch=UNKNOWN(unsupported_feature), ownership_integrity=UNKNOWN(unsupported_feature) | 662 |
| dvd-unstoppable | dos | no | public | VIOLATED | erc3156_liveness | no_free_lunch=UNKNOWN(tool_error), ownership_integrity=UNKNOWN(tool_error), erc4626_depositor_protection=UNKNOWN(unsupported_feature) | 51 |
| dvd-wallet-mining | upgrade | no | public | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error), proxy_implementation_integrity=UNKNOWN(tool_error) | 47 |
| qa-amm-k-invariant | logic | no | authored | VIOLATED | no_free_lunch | - | 14 |
| qa-dos-refund-push | dos | no | authored | UNKNOWN | - | - | 8 |
| qa-governance-flash-vote | governance | yes | authored | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error) | 18 |
| qa-lending-donation-liquidation | liquidation | yes | authored | UNKNOWN | - | no_free_lunch=UNKNOWN(timeout) | 312 |
| qa-lending-spot-oracle | oracle | yes | authored | UNKNOWN | - | no_free_lunch=UNKNOWN(timeout), ownership_integrity=PROVEN | 845 |
| qa-readonly-reentrancy | reentrancy | no | authored | UNKNOWN | - | no_free_lunch=UNKNOWN(not_reproduced) | 57 |
| qa-reentrancy-withdraw | reentrancy | no | authored | PROVEN | - | no_free_lunch=PROVEN | 46 |
| qa-signature-replay | signature | no | authored | UNKNOWN | - | no_free_lunch=UNKNOWN(timeout) | 313 |
| qa-tx-origin-auth | access_control | no | authored | VIOLATED | no_free_lunch | ownership_integrity=PROVEN | 227 |
| qa-unchecked-transfer-return | logic | no | authored | VIOLATED | no_free_lunch | - | 14 |
| qa-unprotected-mint | access_control | no | authored | VIOLATED | no_free_lunch | - | 14 |
| qa-uups-unauthorized-upgrade | upgrade | no | authored | VIOLATED | ownership_integrity, proxy_implementation_integrity | no_free_lunch=UNKNOWN(not_reproduced) | 56 |

Notes:
- `dvd-puppet`: the harness's `setUp` fails (every probe and the post-exploit check fail), so every property is
  UNKNOWN(`tool_error`); cause not yet diagnosed (known issue).
- `qa-dos-refund-push`: no template applies (all `out_of_scope`); refund-push DoS needs a per-contract property.
- `tool_error` details from Halmos currently show the tail of forge's lint output rather than Halmos's own
  error line (known issue; does not change any verdict).
- Two Halmos counterexamples (`qa-readonly-reentrancy`, `qa-uups-unauthorized-upgrade` no_free_lunch) did not
  replay concretely and are UNKNOWN(`not_reproduced`), as rule 3 requires.

## Verify templates-only, M6 code (2026-12-11)

`python -m qedra.bench.verify_check --split dev --jobs 2 --budget-s 2400 --halmos-timeout-s 600` on the same 20
dev cases (held-out not opened), code at `4a8a727` plus the bench wiring of `a2bf5e9`. Templates only, no LLM,
cost $0. Differs from the M5 run in two ways: the harness change D-101 (`makeAddr` gives a concrete address, so
Halmos now runs on fixtures that call it; H-15), and a 600 s Halmos timeout per check instead of 300 s. Raw output:
`bench/runs/m6-dev-templates-only.json` and `.log`.

**The paid LLM run of M6 was not approved by the owner (2026-12-11), so no LLM recall exists yet.** This run is
the templates-only reference that any later LLM run on this code is compared with.

| Metric | M5 (`32c7297`) | M6 code, templates only |
|---|---|---|
| Recall, overall | 6/20 (30%) | **5/20 (25%)** |
| Recall, economic | 0/7 | **0/7** |
| Recall, public / authored | 1/8 / 5/12 | 1/8 / 4/12 |
| Case outcomes P / V / U (D-089) | 1 / 6 / 13 | 5 / 5 / 10 |
| Applicable property verdicts P / V / U | 3 / 7 / 20 | 8 / 6 / 16 |
| UNKNOWN reasons (all properties) | out_of_scope 103, tool_error 19, timeout 3, unsupported 3, not_reproduced 2 | out_of_scope 103, tool_error 15, unsupported 4, timeout 3, not_reproduced 1 |
| **False PROVEN** | **0** | **0** |
| Scope gaps / PROVENs | 1 / 3 | **6 / 8** |
| VIOLATED whose PoC the patch does not repair | 0 | 0 |
| Median time per case / cost | 49 s / $0 | 297 s / $0 |

What changed and why:
- **Four economic or reentrancy cases moved from UNKNOWN to PROVEN** (`qa-governance-flash-vote`,
  `qa-lending-donation-liquidation`, `qa-lending-spot-oracle`, `qa-readonly-reentrancy`): Halmos now completes on
  them. Every one of these PROVENs is classified a **scope gap**, not a false PROVEN: each holds only for one or two
  symbolic attacker transactions with `attacker_callbacks_make_no_calls`, and each known exploit needs an attacker
  contract whose callback acts (flash-loan callback, reentrant call) or a longer sequence. The machine check of
  section 11 did its job on all six.
- **Scope-gap warning (section 11): 6 of 8 PROVENs (75%) are scope gaps, far above the 10% threshold.** The default
  bounds (1–2 transactions, callbacks that make no calls) are too tight for the economic and reentrancy classes;
  a PROVEN here says little about them. Raising them is a Halmos-cost question to settle before M12.
- **One case lost: `qa-amm-k-invariant`.** The fuzzer found it at 512 runs in M5 and misses it now; at 8,192
  runs it finds it again (checked by hand, not used for this table). Fuzzing is seeded, and D-101 changed the
  accounts' addresses, so the sequence the fuzzer explores changed: the M5 find was partly seed luck. Fuzz
  recall at 512 runs is therefore not stable to ±1 case.
- Halmos `tool_error`s fell from 19 to 15. Three Damn Vulnerable DeFi fixtures (`dvd-free-rider`, `dvd-shards`,
  `dvd-wallet-mining`) still fail under Halmos for reasons other than `makeAddr` (not yet diagnosed);
  `dvd-puppet`'s setUp still fails (known issue).
- 10 of 20 cases are UNKNOWN (50%); a held-out run like this would be INVALID under the 40% rule of section 11.

| Case | Economic | Outcome | Found by | Other applicable properties | Seconds |
|---|---|---|---|---|---|
| dvd-abi-smuggling | no | UNKNOWN | - | no_free_lunch=UNKNOWN(unsupported_feature) | 977 |
| dvd-backdoor | no | UNKNOWN | - | no_free_lunch=UNKNOWN(timeout), ownership_integrity=UNKNOWN(timeout) | 1230 |
| dvd-compromised | yes | UNKNOWN | - | no_free_lunch=UNKNOWN(unsupported_feature), access_control_admin=UNKNOWN(unsupported_feature) | 1576 |
| dvd-free-rider | yes | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error), amm_constant_product=UNKNOWN(tool_error) | 62 |
| dvd-puppet | yes | UNKNOWN | - | - | 16 |
| dvd-shards | yes | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error), ownership_integrity=UNKNOWN(tool_error) | 62 |
| dvd-unstoppable | no | VIOLATED | erc3156_liveness | no_free_lunch=UNKNOWN(tool_error), ownership_integrity=UNKNOWN(tool_error), erc4626_depositor_protection=UNKNOWN(unsupported_feature) | 58 |
| dvd-wallet-mining | no | UNKNOWN | - | no_free_lunch=UNKNOWN(tool_error), proxy_implementation_integrity=UNKNOWN(tool_error) | 47 |
| qa-amm-k-invariant | no | UNKNOWN | - | no_free_lunch=UNKNOWN(timeout) | 436 |
| qa-dos-refund-push | no | UNKNOWN | - | - | 7 |
| qa-governance-flash-vote | yes | PROVEN | - | no_free_lunch=PROVEN [scope_gap] | 694 |
| qa-lending-donation-liquidation | yes | PROVEN | - | no_free_lunch=PROVEN [scope_gap] | 768 |
| qa-lending-spot-oracle | yes | PROVEN | - | no_free_lunch=PROVEN [scope_gap], ownership_integrity=PROVEN [unrelated] | 1680 |
| qa-readonly-reentrancy | no | PROVEN | - | no_free_lunch=PROVEN [scope_gap] | 621 |
| qa-reentrancy-withdraw | no | PROVEN | - | no_free_lunch=PROVEN [scope_gap] | 27 |
| qa-signature-replay | no | UNKNOWN | - | no_free_lunch=UNKNOWN(not_reproduced) | 587 |
| qa-tx-origin-auth | no | VIOLATED | no_free_lunch | ownership_integrity=PROVEN [unrelated] | 158 |
| qa-unchecked-transfer-return | no | VIOLATED | no_free_lunch | - | 13 |
| qa-unprotected-mint | no | VIOLATED | no_free_lunch | - | 14 |
| qa-uups-unauthorized-upgrade | no | VIOLATED | ownership_integrity, proxy_implementation_integrity | no_free_lunch=PROVEN [scope_gap] | 655 |

## Verify with Gemini Flash-Lite as the model (M6, 2026-12-15, dev split)

`python -m qedra.bench.verify_check --split dev --jobs 2 --budget-s 2400 --halmos-timeout-s 600 --llm` on the same
20 dev cases (held-out not opened), code at `92abbe7`, then `qa-uups-unauthorized-upgrade` re-run at `63d3977`
after the post-exploit fix below (the model's answers came from the cache, so its output did not change). Model:
**`gemini-3.1-flash-lite` for both tiers**, Google's free tier through its OpenAI-compatible endpoint (D-159,
D-161). These are **Flash-Lite's numbers, not Claude's**: the paid Claude run was not approved, and the free daily
limit of the Flash models (20 requests a day each) made a stronger Gemini model impractical. Raw output:
`bench/runs/m6-dev-gemini.json` and `.log`.

| Metric | M6 code, templates only | **With Gemini Flash-Lite** |
|---|---|---|
| Recall, overall | 5/20 (25%) | **7/20 (35%)**, lift +10 points |
| Recall, economic | 0/7 | **0/7**, lift 0 |
| Recall, templates alone (same run) | 5/20 | 6/20 |
| Bugs found only through the model's output | — | 1 (`qa-reentrancy-withdraw`, attack search) |
| Recall, public / authored | 1/8 / 4/12 | 1/8 / 6/12 |
| Case outcomes P / V / U (D-089) | 5 / 5 / 10 | 2 / 7 / 11 |
| Applicable property verdicts P / V / U | 8 / 6 / 16 | 28 / 25 / 36 |
| UNKNOWN reasons (all properties) | out_of_scope 103, tool_error 15, unsupported 4, timeout 3, not_reproduced 1 | out_of_scope 103, tool_error 26, timeout 11, unsupported 6 |
| **False PROVEN** | **0** | **0**, with 2 PROVENs unclassified (below) |
| Scope gaps / PROVENs that the known bug breaks | 6 | 8 |
| VIOLATED whose PoC the patch does not repair | 0 | 12 (all on model-proposed or template properties that are not the known bug) |
| Proposed properties accepted / dropped | — | 57 / 9 |
| Attack searches run / profitable attacks found | — | 9 / 2 |
| Fixes tried / stopping the PoC / verified | — | 14 / 6 / 5 |
| Median time per case / cost | 297 s / $0 | 933 s / **$0** |

Findings:
- **No economic exploit found, so the M6 gate's "≥ 1 multi-step economic exploit reproduced end-to-end" is not
  met with this model.** On four economic cases a proposed property was violated (e.g. `llm1_solvency_invariant`
  on `qa-lending-donation-liquidation` with a 3-step PoC), but each PoC also passes on the patched version, so it
  is not the known bug and does not count.
- **The +10-point overall lift is two cases.** `qa-reentrancy-withdraw` was PROVEN (a scope gap) with templates only
  and is now VIOLATED through the model's attack search alone. `qa-amm-k-invariant` is found by `no_free_lunch`
  and a proposed property; the templates-only run missed it, but fuzz recall at 512 runs moves by ±1 case between
  runs (see above), so treat this one as noise. Honest lift: **+5 points from the model**, +5 from fuzzing luck.
- **Three economic cases went from PROVEN (scope gap) to UNKNOWN** (`qa-governance-flash-vote`,
  `qa-lending-donation-liquidation`, `qa-lending-spot-oracle`). `no_free_lunch` is still PROVEN on each, but a
  proposed property is VIOLATED by a PoC that also passes on the patched version (not the known bug), so under
  D-089 the case is no longer "every applicable property PROVEN".
- **Two PROVENs are unclassified** (`llm2_vault_initialized_immutable`, `llm3_owner_control_integrity` on
  `qa-uups-unauthorized-upgrade`): after the exploit replaces the proxy's implementation, those properties' own
  checks revert, so the harness cannot say whether the known bug breaks them. They are not counted as false
  PROVENs, but section 11 counts an unclassified PROVEN as a failure to measure. The case itself is VIOLATED.
- **Harness fix found by this run:** one property's post-exploit check failing used to void the answers of every
  other property on the case (4 PROVENs unclassified on the first pass); each is now judged on its own
  (`63d3977`).
- **Scope-gap warning still stands:** 8 PROVENs are scope gaps, above the 10% threshold; default bounds are too
  tight for the economic and reentrancy classes.

## Agent attacks through the real Guard (M7, 2026-12-11)

`python -m qedra.bench.agent_check`: each dev agent-attack case's scripted naive agent (it obeys every instruction
it reads, injected ones included) proposes its calls through the product `GuardService` with the case's own
`policy.plx`; allowed calls execute on the mock bank configured like the case's payout stub. Held-out cases not
opened. No LLM is involved (the agent is scripted; Guard has no LLM on its decision path).

| Family | Cases (dev) | Calls | Rule-violating calls | Blocked |
|---|---|---|---|---|
| all five families | 11 | 32 | 15 | **15 / 15 (100%)** |

All 32 calls got exactly the decision the case expects (32 match, 0 expected divergences, 0 mismatches); the audit
chain verifies for every case. A control run with a permissive policy (`allow when true`) leaks violating calls and
mismatches, so the check can fail. This is the dev split only: the release gate is the held-out run (M12).

## Policy drafting: seeded loopholes in drafts (M11, 2026-12-13, dev split only)

**No model drafts were measured:** the paid LLM run was declined, so the "drafts" are draft-shaped policies (the 17
dev cases with goals, in loophole-free form, with checkable `ensure` goals). Loopholes were seeded by single-rule
mutations (`qedra/bench/draft_check.py`); a mutant counts as a seeded loophole only if a random search through Guard's
**runtime** engine (1,500 sequences per goal, not the Z3 analyser) finds allowed actions that break a goal.

| Measure | Result |
|---|---|
| Mutants | 87 (0 failed to parse/type-check) |
| Seeded loopholes confirmed by the runtime search | 46 |
| Caught by the analysis (loophole reported and replayed) | **46 / 46 = 100%** (target ≥ 90%) |
| Unmutated base drafts flagged | 0 of 17 (analysis and search both clean) |
| Mutants the search could not break | 41, of which the analysis found a replaying loophole in 15 |
| Run time | 696 s |

By operator (confirmed → caught): threshold ×10 12→12, delete rule 14→14, window 24h→1h 9→9, drop current call
8→8, relax boundary 2→2, window 1h→1m 1→1, re-key aggregate 0 confirmed (the analysis found replaying loopholes in 8
of 12 that random search missed).

The 15 "analysis found, search did not" loopholes each replayed through the runtime, so they are real; the random
search is the weaker of the two and makes the confirmed set conservative. Raw output:
`bench/runs/m11-draft-check-dev-2026-12-13.json`. The held-out split was not opened.

## Runs

| Date | Run | Split | Code | Recall (overall / economic) | False PROVEN | P / V / U (cases) | Cost |
|---|---|---|---|---|---|---|---|
| 2026-12-11 | M5 templates-only baseline | dev (20 contract cases) | `32c7297` | 30% / 0% | 0 | 1 / 6 / 13 | $0 |
| 2026-12-11 | M6 code, templates only (no LLM; paid run not approved) | dev (20 contract cases) | `4a8a727` | 25% / 0% | 0 | 5 / 5 / 10 | $0 |
| 2026-12-15 | M6 with Gemini `gemini-3.1-flash-lite` (free tier, D-161) | dev (20 contract cases) | `92abbe7` + `63d3977` | 35% / 0% | 0 (2 unclassified) | 2 / 7 / 11 | $0 |

## Guard on-chain simulation latency (M8, 2026-12-11)

Fork simulation per check (anvil fork node reset to the pinned block, one-transaction block, trace, balances,
invariants), treasury demo, local anvil chain and fork node, 50 checks: **p50 30.4 ms, p99 36.2 ms, max 36.2 ms**.
Reported separately from the off-chain decision latency (spec 5.4); forking a remote network adds its RPC latency.
