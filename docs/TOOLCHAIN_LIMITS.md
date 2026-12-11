# Toolchain limits

Known soundness and completeness caveats of every external tool QEDRA relies on, how each was triggered, and how
QEDRA handles it. **Every caveat maps to a test or to a documented UNKNOWN path.** Section 2A of the product
definition points here for "compiler and toolchain bugs".

Status: Foundry and anvil (spike 1) and Halmos (spike 2) done. Slither, solc-select and Z3 are pending (spikes 3–4).

## Pinned versions

| Tool | Version | Pin | Where |
|---|---|---|---|
| Foundry (forge, anvil, cast) | 1.10.1 (commit 7c15a1d) | sha256 `577ba554…06bc` of the release tarball (D-024) | `docker/analyser.Dockerfile` |
| solc | 0.8.39 (primary), 0.8.25 (Damn Vulnerable DeFi pins `=0.8.25`), 0.8.20 | sha256 from binaries.soliditylang.org `list.json` (D-025) | same |
| forge-std | v1.17.0, commit f3dae6e | git commit, verified after fetch | same, `/opt/deps/forge-std` |
| Halmos | 0.3.3, own venv `/opt/halmos` (bundles z3-solver 4.12.6, yices 2.6.4 via `yices-solver` wheel) | every dependency hash-locked in `docker/halmos-requirements.txt` (D-033) | same |
| Slither | 0.11.6 (crytic-compile 0.4.2), own venv `/opt/slither` | every dependency hash-locked in `docker/slither-requirements.txt` (D-038) | same |
| solc-select | 1.2.0, same venv | artifacts copied from the sha256-verified `/opt/solc` binaries; never downloads (D-039) | same |
| Z3 | 5.5.0 (`z3-solver` wheel), QEDRA's own venv | `uv.lock`; `check_z3_version()` refuses any other build | `pyproject.toml`, image `/opt/qedra/.venv` |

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
| F-10 | **forge deadlocks under a CPU quota below 2.** With `docker --cpus 1` (or 1.5), forge 1.10.1 hangs at 0% CPU in tests that use file cheatcodes (DVD `the-rewarder` setUp: `vm.readFile` + `vm.parseJson`); `TOKIO_WORKER_THREADS`/`RAYON_NUM_THREADS` do not help. Found 2026-12-09. | completeness (hang) | Every forge run gets `cpus=2` (`FORGE_MIN_CPUS`); any other hang is still cut off by the sandbox timeout and becomes UNKNOWN (`timeout`). | `test_forge_test_requests_min_cpus`, `test_bench_reproducer_requests_min_cpus` |
| F-10 | **Whole-project `forge build --ast` can fail where a plain build passes.** On Damn Vulnerable DeFi v4.1.0, `--ast` over all sources fails with `Declaration "WETH" not found` (a symbol re-exported through the circular import `FlashLoanReceiver` ↔ `NaiveReceiverPool`); the plain build and an `--ast` build limited to one test file pass. | DVD (fetched) | Ingest compiles only the fixture's test file and the workspace is pruned to its import closure (D-091); a build failure is UNKNOWN for every property. | M5 dev baseline run (bench/RESULTS.md) |
| F-11 | **Dynamic test linking edits test sources before compiling.** forge 1.10 records `source_edits` in build-info (e.g. `new X()` rewritten) when the project enables it, so AST byte offsets no longer match the file on disk; rewriting a fixture with them truncated DVD's `Unstoppable.t.sol`. | DVD (fetched) | Ingest sets `FOUNDRY_DYNAMIC_TEST_LINKING=false` and rejects any build-info that still records source edits. | `test_build_info_with_source_edits_is_rejected` |

Observed, not a caveat: forge 1.10 runs a built-in linter during `forge build` (e.g. `reentrancy-no-eth` on S2). Its
output is a free hint for property proposal, never a verdict.

## Halmos

Runner: `qedra/adapters/evm_code/halmos.py`. Tests: `tests/unit/test_halmos_parse.py` (real-output fixtures),
`tests/integration/test_toolchain_halmos.py` (sandboxed runs). Symbolic tests: `spikes/toolchain/test/halmos/H1–H5`.

| ID | Caveat | Triggered by | QEDRA handling | Test |
|---|---|---|---|---|
| H-1 | **Partial loop-bound PASS (most important).** When only some paths exceed `--loop`, halmos reports PASS with exit code 0 and silently drops the cut-off paths. Only signal: `num_bounded_loops > 0` in JSON plus a stderr warning. With `--loop 4` and array lengths {2, 6}, the S4 bug (needs 6 iterations) PASSes. | H4 `check_distribute_conserves_symarray` | `halmos_scope()` always sets `max_loop_iterations` to the `--loop` value; the bench harness then classifies the S4 bug as a scope gap, never as covered. Exit code alone is never trusted. | `test_bound_trap_partial_loop_pass`, `test_partial_loop_bound_pass_is_flagged` |
| H-2 | **Dynamic arrays are explored only at configured lengths** (default 0, 1, 2). Raising `--loop` to 8 alone still PASSes S4. | same, default lengths | `Scope` carries `dynamic_array_lengths(max=N)` and `bytes_lengths(max=N)` assumptions; `BugRequirement.min_dynamic_array_length` puts longer-array bugs outside scope. | `test_bound_trap_default_lengths`, `test_scope_array_length_assumption` |
| H-3 | **Foundry ≥ 1.x "dynamic test linking"** rewrites `new X()` in tests into the `deployCode` cheatcode, which halmos 0.3.3 does not support: every test ERRORs. | all H tests on first run | `FOUNDRY_DYNAMIC_TEST_LINKING=false` forced for halmos runs, overriding the project config. | every halmos integration test depends on it |
| H-4 | **A project `halmos.toml` silently changes bounds.** Raw halmos honouring `loop = 1`, `default-array-lengths = '0'` turns the S4 counterexample into a PASS. | negative control in test | Runner passes `--config` to an empty QEDRA-owned file and every scope-relevant flag explicitly. | `test_project_halmos_toml_is_ignored` (with negative control) |
| H-5 | **Symbolic-size memory arrays** passed to an external call (`new address[](n)` with symbolic `n`) are unsupported: `NotConcreteError: symbolic CALLDATACOPY size`, exit STUCK. | H4 `check_distribute_conserves` | STUCK maps to UNKNOWN(`unsupported_feature`), never PASS. Harnesses use symbolic calldata arrays with explicit lengths instead. | `test_unsupported_shapes_are_errors_not_passes` |
| H-6 | **Delegatecall into a symbolic implementation address** crashes halmos (`RecursionError`), exit EXCEPTION. | H3 `check_delegate_to_symbolic_impl` | EXCEPTION maps to UNKNOWN(`tool_error`). Proxy properties are checked against concrete implementations. | `test_unsupported_shapes_are_errors_not_passes` |
| H-7 | **Branch queries time out after 1 ms by default.** Verified in halmos source (`sevm.py`): a branch is followed unless the solver says `unsat`, so a timeout keeps both sides. Over-approximation: PASS stays sound; spurious counterexamples are possible. | by reading source | Counterexamples count only after a Foundry replay (rule 3). Assertion timeouts (`--solver-timeout-assertion`, 60 s) give exit TIMEOUT, which maps to UNKNOWN(`timeout`). | replay requirement enforced by `Verdict` validator; TIMEOUT mapping tested in M5 |
| H-8 | **When every path exceeds the bound**, halmos reports an error, not PASS. | `--loop 4`, `r = 6` | Maps to UNKNOWN(`sequence_bound`/`unsupported_feature`). | `test_all_paths_bounded_is_error_not_pass` |
| H-9 | **Loops with a concrete condition are fully unrolled regardless of `--loop`** (halmos source). The scope then under-states what was explored. | by reading source | Safe for verdicts (claims less). The M2/M12 harness flags any scope gap whose bug sits in a concrete loop for manual review, since a bug there would indicate halmos unsoundness rather than a bound. | harness check (M2) |
| H-10 | **Halmos creates `~/.halmos` at import time**; with `nobody`'s default home (`/nonexistent`) it crashes before running. It also contains a solver auto-download path (with an interactive prompt). | first image run | Image and sandbox set `HOME=/tmp`; the yices binary ships in the venv so no download is attempted; the sandbox has no network and no stdin, so any download attempt fails closed. | image smoke run; all halmos tests |
| H-11 | **Nonlinear arithmetic.** On S2 (mul/div over three symbolic uint256 with bounds ≤ 1e30) yices returned a valid counterexample in under 1 s; no timeout observed on these samples. This is evidence about these samples only, not a general claim. | H2 | Timeouts, when they occur, are UNKNOWN(`timeout`). | `test_bugs_found_with_valid_models` |
| H-12 | **`makeAddr`/`vm.addr` are symbolic.** Under Halmos 0.3.3 they return an unconstrained address, not Foundry's keccak-derived one, so any comparison of fixture addresses forks paths (sample H6: the solver picks `0x1234`). | H6 | Verify's symbolic mode classifies fixture accounts by declared type and records `fixture_accounts_distinct_without_code` on the Scope (D-083). | `test_makeaddr_is_symbolic_under_halmos` |
| H-13 | **`setUp` must be single-path.** A branch in `setUp` (e.g. on a symbolic address) makes Halmos print `setUp() failed: Multiple paths` and report no outcome for any check (sample H7); never a PASS. | H7 | The scan maps a missing outcome to UNKNOWN(`tool_error`); symbolic capital is set inside each check, not in `setUp` (D-083). | `test_multi_path_setup_reports_no_outcome` |
| H-14 | **Model `variable_name` is truncated.** Halmos 0.3.3's JSON sets `variable_name` to the text before the first `_` of the symbol's name, so `s1_fn`, `s1_sender`, `s1_a0` all read `s1`; only `full_name` is unique. Keyed by `variable_name`, values merged and Halmos counterexamples were rebuilt from defaults (5 PoCs failed to replay in the first M5 run). A model can also carry several symbols for one name. | M5 dev run | Models are keyed by `full_name`; a harness name with disagreeing values is an ambiguous model, reported UNKNOWN(`not_reproduced`), never guessed. | `test_halmos_models_are_keyed_by_full_name`, `test_sym_values_rejects_an_ambiguous_model` |

## Slither / solc-select

Runner: `qedra/adapters/evm_code/slither.py`; in-sandbox fact extractor: `qedra/adapters/evm_code/tools/slither_extract.py`.
Tests: `tests/unit/test_slither_parse.py` (real-output fixtures), `tests/integration/test_toolchain_slither.py`
(sandboxed runs). Slither output is **never** a verdict (D-041): detector results are leads for property proposal,
and structural facts feed the `ContractModel` (M5).

| ID | Caveat | Triggered by | QEDRA handling | Test |
|---|---|---|---|---|
| S-1 | **Storage touched by inline assembly is invisible** to Slither's state read/write sets. `distribute` is reported as writing only `totalCredited`; the balance slots written by Yul `sstore` in `_credit` are missing, and `balanceOf` reads "nothing". | S4 | The extractor lists the Yul builtins each function reaches (transitively) and sets `facts_complete = false`; the parser rejects any output claiming completeness with reachable assembly. Such sets are a lower bound only. | `test_assembly_storage_invisible_but_flagged`, `test_facts_completeness_claim_is_checked` |
| S-2 | **A Yul `delegatecall` is not a low-level call** in Slither's model: the proxy fallback reports no calls at all. | S3 `MiniProxy.fallback` | Same flag; `yul_builtins` contains `delegatecall`. Proxies are analysed through explicit implementation pairs (S-5), never through the fallback's call set. | `test_proxy_delegatecall_and_constant_slot` |
| S-3 | **`sstore(CONST, v)` is reported as a write to the constant `CONST`** and emits no `sstore` builtin, so a builtin scan alone misses it. | S3 `upgradeTo` (writes "IMPL_SLOT") | `reaches_assembly` (any assembly reachable) also clears `facts_complete`. | `test_proxy_delegatecall_and_constant_slot` |
| S-4 | **Detectors miss every semantic bug in the samples**: S2 share inflation, S4 double credit at index 5, S5 overload pause bypass, S3 storage collision. Slither has no economic or functional-correctness reasoning. | S2, S4, S5, S3 | "No Slither finding" never contributes to PROVEN or to a "clean" report line. Bugs are found by properties + checkers (M5/M6). | `test_semantic_bugs_not_detected` |
| S-5 | **Storage-layout collisions are only reported by `slither-check-upgradeability`, and only when V1/V2 are named explicitly** (`order-vars-contracts`). Proxy+V1 alone reports nothing about it; the uninitialised implementation appears only as the informational `initialize-target`, with no takeover warning. | S3 | `check_upgradeability()` refuses to run without an explicit pairing; M5 derives pairs from deployment scripts or the user, and states in the report when none was available. | `test_upgradeability_needs_explicit_pairing` |
| S-6 | **Context-free false positives**, e.g. High-impact `uninitialized-state` on `CounterV2.owner`, which is set through proxy storage. | S3 | Same as S-4: leads only. | `test_context_false_positive` |
| S-7 | Positive control: C3 linearization, `super` resolution and overloads are modelled correctly (`Base.feeBps` → `Fees.feeBps`; distinct facts per overload). The S5 pause asymmetry is visible as a fact (`paused` in `condition_state_read` of one overload only), though no detector reports it. | S5 | Facts used by M5 templates (e.g. guard asymmetry across overloads). | `test_inheritance_and_overloads_resolved` |
| S-8 | **solc-select downloads compilers at run time**: its `solc` shim installs "latest" from the network when no version is installed, and artifacts live under `$VIRTUAL_ENV` or `~`. | by reading source; in sandbox | Image pre-populates `/opt/slither/.solc-select` from the verified `/opt/solc` binaries; every run sets `VIRTUAL_ENV` and `SOLC_VERSION`. An uninstalled version fails with "not installed" (no fetch; sandbox has no network anyway) → UNKNOWN. | `test_solc_select_never_downloads`, `test_slither_env_pins_solc_select` |
| S-9 | **Exit codes don't mean success**: `slither` exits 255 whenever it has results; only the JSON `success` flag distinguishes "ran, no findings" from "did not run". `slither-check-upgradeability` JSON has no `impact` field. | every run | Parser requires `success: true`; anything else raises `SlitherOutputError` → UNKNOWN(`tool_error`). | `test_failed_run_is_an_error_not_an_empty_result`, `test_compile_error_is_unknown_not_clean` |
| S-10 | **crytic-compile's Foundry mode skips `test/` and `script/`**, and duplicate contract names across files are ambiguous in Slither's name-based lookup. | samples (11 `src` contracts analysed) | Facts are produced for `src/` only; duplicate names make the parser raise rather than guess. | `test_facts_schema_and_duplicates` |

## Z3

Layer: `qedra/core/analysis/smt.py` (one `Query` = one fresh Z3 context). Tests: `tests/unit/test_smt.py`
(semantics, differential agreement with the runtime money functions), `tests/unit/test_smt_sequences.py` (bounded
sequences, rate loopholes, replayed concretely), `tests/unit/test_smt_evm_arith.py` (S2 arithmetic),
`tests/integration/test_toolchain_z3.py` (inside the analyser image under the sandbox).

| ID | Caveat | Triggered by | QEDRA handling | Test |
|---|---|---|---|---|
| Z-1 | **Integer division semantics.** SMT-LIB `div`/`mod` are Euclidean; Python's are floored: `-7 div -2 = 4` but `-7 // -2 = 3`; `-7 mod -2 = 1` but `-7 % -2 = -1`. z3py's `/` on two Ints silently means `div`. | probe | Encoders divide only by a positive Python int, where both agree; the rounding helper rejects any other divisor. | `test_z1_euclidean_division_differs_from_python` |
| Z-2 | **Unconstrained variables are not numerals**: `model.eval(b)` returns the symbol `b`. | probe | Always `model_completion=True`; any non-numeral value raises instead of being reported. | `test_z2_unconstrained_variables_are_completed` |
| Z-3 | **Irrational witnesses.** Nonlinear real arithmetic returns algebraic numbers (`r*r == 2` gives `1.4142135623?`). A money witness must be exact. | probe | An algebraic value turns SAT into UNKNOWN(`unsupported_feature`), never an approximation. | `test_z3_irrational_witness_is_unknown` |
| Z-4 | **Nonlinear integer arithmetic is undecidable**: `x³+y³=z³` returns `unknown`. Reason strings: `timeout` (wall clock), `canceled` or `max. resource limit exceeded` (rlimit, depending on where it ran out). | probe | All map to UNKNOWN(`timeout`); other `unknown` reasons map to UNKNOWN(`unsupported_feature`); a Z3 exception maps to UNKNOWN(`tool_error`). Never "no loophole". | `test_z4_nonlinear_integer_timeout_is_unknown` |
| Z-5 | **Models depend on process history.** Three identical queries with the same seed in Z3's shared main context gave three different models; a fresh context per query gave one model, identical across processes. | probe | `Query` always owns a fresh `z3.Context` (D-042). Witnesses are still replayed, never trusted for identity. | `test_z5_fresh_context_makes_models_deterministic` |
| Z-6 | **Wall-clock timeouts are load-dependent and overshoot** (a 20 s timeout returned after 23 s). | probe | `rlimit` is the primary, deterministic budget; the timeout is a safety net (D-043). | `test_z6_rlimit_is_a_deterministic_budget` |
| Z-7 | **256-bit nonlinear bitvectors find bugs but rarely prove.** On S2: the zero-share bug was found as BV256 in ~6 s; the true round-trip property timed out as BV256 and was proved in 0.05 s as Int with explicit `< 2**256` bounds. | S2 | Checked arithmetic is encoded as Int with range bounds; BV results that exhaust the budget are UNKNOWN(`timeout`). | `test_s2_round_trip_bv256_times_out_as_unknown`, `test_s2_round_trip_never_gains_proved_with_int_encoding`, `test_s2_zero_share_deposit_found_and_replays` |
| Z-8 | **The Int encoding is unsound for wrap-around.** `unchecked { a + b < a }` is satisfiable as BV and *unsatisfiable* as bounded Int: an Int "proof" there would be a false PROVEN. | probe (S4 `sum` style assembly) | Int only for checked arithmetic, recorded as a `checked_arithmetic` assumption on the `Scope`; `unchecked` blocks and assembly use BV (D-044, enforced in M5). | `test_unchecked_wraparound_needs_bitvectors` |
| Z-9 | **Bounded sequences only.** A sequence encoding proves "no loophole within k actions", nothing more. Linear window encodings scaled well here (k = 24 in under 0.3 s); this is evidence about these encodings only. | split-payment policies | Reported as `no loophole within <k> actions` (spec 5.3); longer needs are UNKNOWN(`sequence_bound`). | `test_fixed_policy_no_loophole_within_k`, `test_count_limit_closes_split_loophole_within_k` |
| Z-10 | **Version pin.** Encodings and reason strings were validated on 5.5.0.0 only. | n/a | `check_z3_version()` refuses other builds; the image ships the same wheel (sandboxed run checks it). | `test_pinned_version`, `test_z3_runs_in_sandbox` |

Not a Z3 caveat, but found with it: read literally, the spec's window `(now − window, now)` excludes an earlier-decided
action that carries the *same* timestamp, so same-tick splits dodge even a correct per-actor limit
(`test_open_window_reading_has_same_timestamp_loophole`). Proposed fix in `docs/SPEC_AMENDMENTS.md` A-002 (owner
decision); until then the analyser and runtime use the inclusive reading (D-047).

