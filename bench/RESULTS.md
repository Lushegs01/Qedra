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

## Runs

| Date | Run | Split | Code | Recall (overall / economic) | False PROVEN | P / V / U (cases) | Cost |
|---|---|---|---|---|---|---|---|
| 2026-12-11 | M5 templates-only baseline | dev (20 contract cases) | `32c7297` | 30% / 0% | 0 | 1 / 6 / 13 | $0 |
