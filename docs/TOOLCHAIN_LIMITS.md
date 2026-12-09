# Toolchain limits

Known soundness and completeness caveats of every external tool QEDRA relies on, how each was triggered, and how
QEDRA handles it. **Every caveat maps to a test or to a documented UNKNOWN path.** Section 2A of the product
definition points here for "compiler and toolchain bugs".

Status: Foundry and anvil done (M1 spike 1). Halmos, Slither, solc-select and Z3 are pending (M1 spikes 2–4).

## Pinned versions

| Tool | Version | Pin | Where |
|---|---|---|---|
| Foundry (forge, anvil, cast) | 1.10.1 (commit 7c15a1d) | sha256 `577ba554…06bc` of the release tarball (D-024) | `docker/analyser.Dockerfile` |
| solc | 0.8.39 (primary), 0.8.20 | sha256 from binaries.soliditylang.org `list.json` (D-025) | same |
| forge-std | v1.17.0, commit f3dae6e | git commit, verified after fetch | same, `/opt/deps/forge-std` |
| Halmos | 0.3.3 (latest on PyPI, 2026-12-09) | pending spike 2 | |
| Slither | 0.11.6 | pending spike 3 | |
| solc-select | 1.2.0 | pending spike 3 | |
| Z3 | 5.5.0 (`z3-solver` wheel) | `uv.lock` | |

Samples used (all original code, `spikes/toolchain/src/`):

| # | Sample | Deliberate feature / bug |
|---|---|---|
| S1 | `BareERC20` | none: the baseline |
| S2 | `RoundingVault` (ERC4626-style) | share inflation through direct donation; floor rounding |
| S3 | `MiniProxy` + `CounterV1/V2` | EIP-1967 slots in assembly, delegatecall; storage-layout collision on upgrade; uninitialised implementation |
| S4 | `AssemblyLoops` | storage written via hand-computed slots in assembly; double credit at loop index 5 |
| S5 | `OverloadVault` (diamond inheritance) | C3 linearization with `super`; pause check missing in one overload |

## Foundry / anvil

| ID | Caveat | Triggered by | QEDRA handling | Test |
|---|---|---|---|---|
| F-1 | **A fuzz or invariant PASS is not a proof.** Coverage is bounded by input ranges, runs and depth. The same conservation property passes when batch size is bounded to 5 and fails at 6. | S4 `testFuzz_distribute_conserves_upto5` passes 512/512 runs; unbounded variant fails at n=6 | A forge PASS never produces PROVEN. It can only support a bounded claim whose `Scope` states the bound actually explored, or the result is UNKNOWN. Enforced in the M5 checker layer. | `test_s4_bound_trap` |
| F-2 | **`vm.prank` is consumed by the next call, including a `new` expression evaluated inside the arguments.** `vm.prank(admin); p.upgradeTo(address(new V2()))` pranks the deployment, not `upgradeTo`. | S3, first draft of the collision test failed with `not admin` | Generated harnesses (M6) must hoist deployments out of argument lists; the harness linter rejects `prank` followed by a call whose arguments contain `new`. A harness that fails for this reason is discarded, never reported as a finding. | `test_s3_proxy_and_storage_collision` (correct pattern); linter test in M6 |
| F-3 | **Invariant fuzzing finds symptoms, not economic harm.** Unguided fuzzing hit "positive deposit minted 0 shares" in 3 calls, but by a single actor (self-griefing). It does not show that an attacker profits at a victim's expense. | S2 `invariant_no_zero_share_deposit` | Economic properties (no-free-lunch) need an explicit profit oracle across distinct actors. Symptom invariants are reported as such, never as "exploit found", until an explicit PoC like `test_QEDRA_share_inflation` reproduces profit. | `test_s2_invariant_finds_rounding_symptom_not_profit` |
| F-4 | **No replay of earlier failures in a fresh sandbox.** Forge persists failing inputs in `cache/…`; each sandbox run starts empty, so determinism comes from the seed alone. | every sandbox run | `forge_test()` always passes `--fuzz-seed`. | `test_runs_are_deterministic_with_fixed_seed` |
| F-4b | **Invariant counterexamples depend on the test selection.** Same seed and same `--match-path` give identical sequences; running the full suite found a different (equally valid) sequence. | S2 run alone vs. full suite | Evidence records forge version, seed **and** match filters; replay uses the identical invocation. | `test_invariant_counterexample_depends_on_test_selection` |
| F-5 | **Fork drift.** A fork without `--fork-block-number` follows the upstream chain silently. Shown offline with two anvils: upstream moved from 100 to 1000 tokens; pinned fork stayed at 100, unpinned showed 1000. | `spikes/toolchain/script/fork_drift.sh` | Every simulation pins a block; `Scope.fork_block_range` records it; an unpinned fork request is refused (M8). | `test_fork_pinning_vs_drift` |
| F-6 | **JSON shape of invariant failures (forge 1.10).** Top-level `reason` and `counterexample` are `null`; the data is in `invariant_failures[*]` with `{"Sequence": [count, [calls]]}`. A naive parser would read "failed with no evidence". | S2 invariant | Parser normalises both shapes; any output it cannot parse raises `ForgeOutputError`, mapped to UNKNOWN(`tool_error`), never guessed. | `test_invariant_failure_shape_of_forge_1_10`, `test_unparseable_output_raises_instead_of_guessing` |
| F-7 | **Writes into the project tree.** With a read-only source mount, forge fails to write `out/`, `cache/` and the fuzz/invariant failure directories; `--cache-path` does not cover the failure directories. | first sandbox run (`Read-only file system (os error 30)`) | `FOUNDRY_SANDBOX_ENV` redirects all four into tmpfs. | `test_all_five_samples_compile_and_run` (asserts no read-only error) |
| F-8 | **No compiler download in the sandbox.** `offline = true`; solc must be pre-installed. A project pinning a solc version the image lacks cannot compile. | by design | Compile failure → UNKNOWN(`unsupported_feature`, "solc X not installed"); M5 maps project pragmas to installed compilers before running. | M5 (pending) |
| F-9 | **Mainnet forking needs an archive RPC endpoint**, which this environment does not have. | n/a | Demos run on a local anvil chain with deployed contracts; mainnet fork is optional and needs a user-provided RPC secret. | n/a (decision for M8) |

Observed, not a caveat: forge 1.10 runs a built-in linter during `forge build` (e.g. `reentrancy-no-eth` on S2). Its
output is a free hint for property proposal, never a verdict.
