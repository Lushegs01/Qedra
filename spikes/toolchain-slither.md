# Spike: Slither 0.11.6 + solc-select 1.2.0 (M1, spike 3 of 4)

Timebox: one session. Status: done. Caveats S-1..S-10 in `docs/TOOLCHAIN_LIMITS.md`.

## Question
Can Slither give QEDRA trustworthy *structure* (contracts, state, functions, calls, inheritance) for the
`ContractModel` (M5), where are its IR gaps on the five samples, and can solc-select run with no network?

## What I tried
1. Installed both in a scratch venv; read solc-select's source for where artifacts live and when it downloads.
2. Ran all 102 detectors on S1–S5 (22 results) and compared them with the deliberate bugs.
3. Wrote an extractor over Slither's Python API (state read/write, conditions, internal/high/low-level calls,
   linearization, overload resolution) and probed S3/S4/S5 specifically.
4. Ran `slither-check-upgradeability` for CounterV1→CounterV2 and CounterV1 behind MiniProxy.
5. Built the hash-locked venv into the analyser image and ran everything in the sandbox (no network, read-only
   source, UID 65534).

## What worked
* Runs end-to-end in the sandbox in ~1–2 s per call on the samples. Foundry compilation via crytic-compile honours
  `FOUNDRY_OUT` etc., so the read-only mount is fine.
* Inheritance/C3/`super`/overload modelling is correct (S-7), and the S5 pause asymmetry is visible as a fact.
* The storage collision is found by `slither-check-upgradeability` once the pair is named (S-5).
* solc-select works offline once its artifact dir is pre-populated; an uninstalled version errors rather than fetching.

## What did not
* Assembly is a blind spot for the facts that matter most (S-1..S-3): hand-computed balance slots, a Yul delegatecall
  and `sstore(CONST, …)` all disappear or are misreported. Mitigated by reporting reachable Yul builtins/assembly and a
  `facts_complete` flag the parser cross-checks; downstream code must treat flagged sets as lower bounds.
* No detector reports any of the semantic sample bugs (S-4), and one High result is a context false positive (S-6).

## Options considered
* Treat detector output as findings → rejected: unsound and incomplete on our own samples (D-041).
* Parse Slither's printers' text output → rejected: unstable format; the Python API + typed parser is stricter.
* Let solc-select install from the network at build time → rejected in favour of copying the verified binaries (D-039).

## Recommendation
Use Slither for structure and leads only. M5's `ContractModel` consumes `slither_facts()` and must propagate
`facts_complete = false` (e.g. no template may assume a function has no storage effects). Upgrade pairs must come from
deployment scripts or the user. Next: spike 4 (Z3).
