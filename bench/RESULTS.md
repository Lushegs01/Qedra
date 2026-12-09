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

## Runs

None yet. The first entry will be the M5 templates-only baseline on the dev split.
