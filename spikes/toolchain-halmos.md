# Spike 2: Halmos (bounded symbolic testing) in the sandbox

Timebox: one session (2026-12-09). Outcome: **works with five mandatory guards; adopted.**

## What I tried

1. Read halmos 0.3.3's actual flags and defaults (`--loop 2`, array lengths `0,1,2`, bytes `0,65,1024`,
   solver yices, branching timeout 1 ms, assertion timeout 60 s, `ROOT/halmos.toml` config).
2. Installed halmos in an isolated, hash-locked venv in the analyser image (`/opt/halmos`); it pins z3 4.12.6,
   which would otherwise collide with QEDRA's z3 5.5.
3. Wrote symbolic `check_*` tests for all five samples (`spikes/toolchain/test/halmos/H1–H5`).
4. Probed the bound behaviour on S4 (bug needs 6 iterations) with every combination of `--loop` and array lengths.
5. Read halmos source where behaviour mattered for soundness (branch timeouts, exit codes, config loading,
   build-output path, solver lookup).
6. Product code: `qedra/adapters/evm_code/halmos.py` (sandboxed runner, strict parser, `halmos_scope()`), and
   `Scope.covers()` extended for explored array lengths.

## Results (all in the sandbox)

| Test | Result | Meaning |
|---|---|---|
| H1 transfer/transferFrom (correct ERC20) | PASS | baseline |
| H2 inflation, 3 symbolic amounts | counterexample, d2 = 1 after a 2^99 donation, < 1 s | nonlinear maths handled here |
| H3 only admin upgrades | PASS | |
| H3 owner survives upgrade | counterexample (loop bound also hit) | storage collision |
| H3 delegatecall to symbolic impl | EXCEPTION (RecursionError) | H-6 |
| H4 memory array of symbolic size | STUCK | H-5 |
| H4 symbolic calldata array, defaults | **PASS** (lengths 0–2) | H-2 trap |
| H4 `--loop 8`, defaults | **PASS** (lengths 0–2) | raising --loop alone is not enough |
| H4 `--loop 4`, lengths {2, 6} | **PASS, exit 0, num_bounded_loops = 1** | H-1 trap |
| H4 `--loop 4`, length 6 | error (all paths bounded) | H-8 |
| H4 `--loop 8`, length 6 | counterexample with 6 recipients | bug found once bounds suffice |
| H5 paused withdrawals | counterexample via `withdraw(uint256,address)` | |

## What did not work at first (fixed)

- Every test errored with `Unsupported cheat code: deployCode(string)`: Foundry 1.10's default dynamic test
  linking (H-3). Forced off.
- Halmos crashed at import as `nobody` (`/nonexistent/.halmos`) (H-10). `HOME=/tmp`.
- My first "project halmos.toml is ignored" test could not fail (CLI flags beat the config anyway). Added a
  negative control proving the hostile config really changes the result when honoured.
- The fork-drift script from spike 1 raced under load (`sleep 1`); replaced with RPC readiness polling and verified
  3/3 under four CPU-saturating containers.

## Options remaining

- Halmos invariant mode (`--invariant-depth`) not yet exercised; it is the route to multi-step symbolic properties
  and needs its own scope mapping (`max_sequence_length = depth`). Do it in M5 when templates need it.
- Counterexample replay in Foundry (turning a halmos model into a `test_QEDRA_*` test) is M5 work; until then a
  halmos counterexample is a candidate, not a VIOLATED.

## Recommendation

Adopt halmos 0.3.3 with the guards above. The soundness-critical rule: **a halmos PASS supports exactly the
`Scope` `halmos_scope()` derives from the flags used (loop bound, explored array and bytes lengths), never more,
regardless of exit code.** Default bounds for QEDRA scans should be at least `--loop 8` with array lengths
`{0,1,2,4,8}`, tuned on the dev split in M5 against cost; any change is recorded in the Scope automatically.
Next: Slither + solc-select (spike 3).
