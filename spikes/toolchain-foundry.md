# Spike 1: Foundry (forge, anvil) in the sandbox

Timebox: one session (2026-12-09). Outcome: **works; adopted.**

## What I tried

1. Pinned Foundry 1.10.1 (release tarball, sha256), solc 0.8.39 and 0.8.20 (official checksums) and forge-std v1.17.0
   (commit), all baked into `docker/analyser.Dockerfile`. Nothing is downloaded at analysis time.
2. Wrote five original sample contracts (`spikes/toolchain/src/`) with deliberate bugs chosen to stress each tool,
   plus a Foundry test per sample: unit, fuzz, invariant (handler-based) and explicit `test_QEDRA_*` PoCs.
3. Ran `forge test --json` through `qedra.sandbox` (no network, read-only staged source, UID 65534, tmpfs).
4. Fork drift, offline: one anvil plays the chain, a second forks it pinned and a third forks it unpinned.
5. Wrapped it as product code: `qedra/adapters/evm_code/foundry.py` (`forge_test`, typed `ForgeTestOutcome`,
   strict JSON parser).

## What worked

- Full suite, five samples, in the sandbox: ~1.4 s. Results match the intended bugs exactly:
  - S4 double credit found by fuzzing at n = 6; the property bounded to n ≤ 5 passes (the bound trap, F-1).
  - S5 pause bypass through the second `withdraw` overload found by fuzzing raw selectors.
  - S2 inflation *mechanism* found by unguided invariant fuzzing in 3 calls; the profitable attack is shown by the
    explicit PoC (F-3).
  - S3 storage collision and uninitialised implementation reproduced by explicit tests.
- Fork pinning works offline and drift is reproducible (F-5).
- Fixed seed gives deterministic results for a fixed invocation (F-4, F-4b).

## What did not work at first (fixed)

- Read-only source: forge writes `out/`, `cache/` and failure-persistence dirs inside the project (F-7). Fixed with
  `FOUNDRY_*` env redirection.
- Invariant failures carry their counterexample in a separate JSON field (F-6). Parser fixed; unknown shapes raise.
- My own test bug: `vm.prank` consumed by a `new` in the argument list (F-2). Relevant to M6 harness generation.

## Options remaining

- Mainnet-fork simulation needs a user-provided archive RPC (F-9). Not needed for v0.1 demos (local anvil chain).
- Foundry's `--json` output is not a stable, versioned schema. Pinning the version and keeping a real-output fixture
  (`tests/fixtures/forge_test_s4.json`) catches changes on upgrade.

## Recommendation

Adopt Foundry 1.10.1 as the fuzz/invariant and PoC runner. Treat every forge PASS as bounded evidence only. Record
forge version, seed and match filters in every piece of evidence. Next: Halmos spike (spike 2), which reuses these
five samples; the S4 loop-bound trap is the key test of `Scope` labelling for symbolic results.
