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

## Runs

None yet. The first entry will be the M5 templates-only baseline on the dev split.
