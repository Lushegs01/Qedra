# PROGRESS

## Session 1 — 2026-12-09
Milestone: M0 Scaffold, CI, Docker sandbox, core models incl. Money — status: done (gate passed locally; first GitHub Actions run pending a git remote, see open questions)

Gate evidence:
```
$ uv sync --locked
Resolved 27 packages in 1ms
Checked 26 packages in 0.21ms
$ uv run ruff check . && uv run ruff format --check .
All checks passed!
38 files already formatted
$ uv run mypy
Success: no issues found in 33 source files
$ uv run pytest -q
.....................................................                    [100%]
53 passed in 6.13s
$ uv run pytest -q -m sandbox -rA
PASSED tests/integration/test_sandbox.py::test_no_network
PASSED tests/integration/test_sandbox.py::test_fork_network_has_no_egress
PASSED tests/integration/test_sandbox.py::test_source_is_read_only_and_runs_unprivileged
PASSED tests/integration/test_sandbox.py::test_stage_source_does_not_follow_symlinks
PASSED tests/integration/test_sandbox.py::test_timeout_kills
PASSED tests/integration/test_sandbox.py::test_memory_limit_enforced
PASSED tests/integration/test_sandbox.py::test_pids_limit_enforced
PASSED tests/integration/test_sandbox.py::test_positive_control_unsandboxed_container_has_egress
8 passed, 45 deselected in 5.77s
$ uv run pytest -q tests/unit/test_money.py
24 passed in 0.86s
$ python3 -c "import yaml; ...load('.github/workflows/ci.yml')"
ci.yml parses; steps: 7
$ docker build ... -f docker/analyser.Dockerfile -t qedra-analyser:dev . && docker run --rm --network none qedra-analyser:dev version
0.0.1
$ docker run --rm --entrypoint sh qedra-analyser:dev -c 'id'
uid=65534(nobody) gid=65534(nogroup) groups=65534(nogroup)
$ docker history --no-trunc qedra-analyser:dev | grep -ci "ccr\|BEGIN CERT"
0
```
Gate mapping: CI commands (`ruff`, `ruff format --check`, `mypy --strict`, `pytest`) green → yes, run locally with the
exact commands of `.github/workflows/ci.yml`. Sandbox network-block test passes → `test_no_network`,
`test_fork_network_has_no_egress`, with a passing positive control proving the probe is not vacuous. Money property
tests pass → `tests/unit/test_money.py` (24 tests, hypothesis-based).

Work done:
- `PLAN.md`: mission, milestone order (confirmed as specified), ranked risks, decisions needed.
- Repository layout per Section 4; `uv` project with locked dependencies.
- Core models (`qedra/core/models/`): `Money`/`Asset`/`Rate` with the single shared conversion function
  `convert_minor_units`; `Action` (with exact-JSON arguments, canonical hashing and Section 5.4 dedup keys);
  `Context` (beneficiaries, rates with staleness, allowlists; missing facts raise); `Scope` with `covers()` for the
  bench harness; evidence types; `Verdict` and `Decision` whose validators make dishonest results unconstructible.
- Docker sandbox (`qedra/sandbox/docker.py`): no network / internal-only fork network, staged read-only source,
  read-only rootfs, cap-drop ALL, no-new-privileges, UID 65534, CPU/memory/pids limits, timeout kill.
- CI workflow (actions pinned by SHA), analyser Dockerfile (digest-pinned base, optional CA build secret).
- README (incl. Section 2A scope), SECURITY.md, COMPLIANCE.md (explicitly not certified), DECISIONS.md, LICENSE
  placeholder.
- Two real bugs found by the property tests and fixed with regression tests: `Decimal` context rounding at 28
  digits (corrupted amounts > 10^28 minor units and merged distinct amounts in idempotency hashes), and pydantic lax
  mode silently coercing float tool arguments into lossy `Decimal`s (D-006, D-007).

Decisions made: D-001 … D-017 (all in DECISIONS.md). Most consequential: D-004 (round magnitude up, away from zero,
for negative amounts), D-013 (ambiguous scope counts as inside scope), D-014 (honesty enforced in validators).

Open questions for the user (answered in session 1b below):
- **Git remote.** This session runs in an ephemeral cloud container and the repository has no remote. Please
  provide (or let me attach) a GitHub repository to push to; until then the work exists only in this container and
  the first real GitHub Actions run cannot happen.
- **Licence** for the repository (placeholder: all rights reserved).
- **D-004** confirmation: negative amounts round away from zero on conversion.

Known issues:
- Docker Hub returned 429 (rate limit) once in this environment; tests now reuse the digest-pinned local image.
- Docker isolation is not a VM boundary; gVisor/VM option planned for M13 (SECURITY.md).
- In this dev container the Docker daemon had to be started manually (`dockerd`); not an issue on GitHub runners.

Next session starts at: M1 toolchain spike — install and pin Foundry (forge/anvil), Halmos, Slither, solc-select in
the analyser image; write the five specified sample contracts under `spikes/toolchain/samples/`; first spike is
Foundry + anvil (`spikes/toolchain-foundry.md`).

## Session 1b — 2026-12-09
Milestone: M0 follow-up (owner decisions applied) — status: done; push blocked on repo creation

Gate evidence:
```
$ uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q
All checks passed!
42 files already formatted
Success: no issues found in 34 source files
67 passed in 6.92s
$ (guard check) echo '// third party' > bench/contracts/x.sol && uv run pytest -q tests/unit/test_repo_hygiene.py
E       AssertionError: bench/ has files but no bench/LICENSES.md: ['bench/contracts/x.sol']
1 failed, 2 passed
$ (guard check) file placed in bench/fetched/ instead
3 passed
```

Work done:
- D-004 confirmed; spec amended (`docs/SPEC_AMENDMENTS.md` A-001): §5.2 prose and Z3 encoding are now
  `sign(x)·ceil(|x|)`. Tests pin the documented examples, a property test asserts equality with
  `sign(x)*math.ceil(abs(x))` and inequality with `ceil(x)` for every negative non-integer, chained conversion test.
- `ConversionRecord` / `convert_with_record`: rounded amount canonical, exact rational as debug field (D-021).
- Proprietary LICENSE text (D-018); monorepo decision (D-022).
- D-023: `bench/fetched/` and vendored `spikes/**/lib/` gitignored; `tests/unit/test_repo_hygiene.py` blocks unsigned
  bench files and `.env*`; `scripts/hooks/pre-push` runs it before any push (`core.hooksPath` set).
- README: licence note and fresh-clone resume command.

Decisions made: D-018 … D-023 (D-017 superseded).

Open questions for the user (resolved in session 1c):
- Create the empty private repo `Lushegs01/qedra` on github.com (no README/licence/.gitignore, so the first push is
  clean). This session's GitHub credential can attach but not create repositories.
- ~~LICENSE holder/contact~~ filled in (Moses Olusegun Irebami, Qedra Inc; ire1bami@gmail.com).
- ~~"half-away-from-zero" wording~~ owner confirmed the formula `sign(x)·ceil(|x|)` is the intent (A-001).

Known issues: as session 1.

Next session starts at: push to `Lushegs01/qedra`, confirm the first GitHub Actions run is green (paste its result
here), then M1 toolchain spike (Foundry + anvil first).

## Session 1c — 2026-12-09
Milestone: M0 — status: done, including the first GitHub Actions run

Gate evidence:
```
$ git push -u origin main          # pre-push hygiene hook ran first
3 passed in 0.11s
 * [new branch]      main -> main
$ gh run watch 48379818140 -R Lushegs01/Qedra --exit-status
✓ python in 30s
  ✓ Install  ✓ Lint  ✓ Type check  ✓ Pre-pull sandbox test image
  ✓ Tests (unit + sandbox integration; sandbox tests fail, never skip, if Docker is missing)
$ gh run view 48379818140 --log | grep passed
All checks passed!
67 passed in 7.67s      # 0 skipped: sandbox tests and the egress positive control ran on the GitHub runner
```

Work done:
- Commit author email set to ire1bami@gmail.com (name kept "QEDRA build"); history rewritten before first push.
- Pushed to private repo `Lushegs01/Qedra` (GitHub canonical name has a capital Q; remote updated).

Decisions made: none.
Open questions for the user: none.
Known issues: none new.

Next session starts at: M1 toolchain spike: pin Foundry (forge/anvil), Halmos, Slither and solc-select in the analyser
image; write the five sample contracts under `spikes/toolchain/samples/`; first spike `spikes/toolchain-foundry.md`.

## Session 2 — 2026-12-09
Milestone: M1 Toolchain spike — status: in progress (spike 1 of 4 done: Foundry + anvil)

Gate evidence (spike 1):
```
$ docker build ... -f docker/analyser.Dockerfile -t qedra-analyser:m1 .   # all sha256 checks pass
$ docker run --rm --network none --entrypoint sh qedra-analyser:m1 -c 'forge --version | head -1; solc --version; id'
forge Version: 1.10.1
Version: 0.8.39+commit.ce47f2c8.Linux.g++
uid=65534(nobody) gid=65534(nogroup) groups=65534(nogroup)
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q
82 passed in 16.34s
$ uv run ruff check . && uv run mypy
All checks passed!
Success: no issues found in 37 source files
```
Sandboxed forge results per sample (no network, read-only source):
```
S1 invariant_supply_equals_sum_of_balances     Success   (64 runs, 2048 calls)
S2 invariant_no_zero_share_deposit             Failure   sequence deposit/donate/deposit, single actor (F-3)
S2 test_QEDRA_share_inflation                  Success   victim 0 shares, attacker redeems 20_000e18 + 1
S3 test_QEDRA_upgrade_storage_collision        Success   owner reads old count slot after upgrade
S3 test_QEDRA_implementation_uninitialized     Success
S4 testFuzz_distribute_conserves               Failure   "assertion failed: 7 != 6", counterexample n=6
S4 testFuzz_distribute_conserves_upto5         Success   512 runs  <- the bound trap (F-1)
S5 testFuzz_paused_means_no_withdrawal         Failure   selector 0x7f265a14 = withdraw(uint256,address)
fork_drift.sh: pinned_block=2 balance_at_N=100; upstream_now=1000 pinned_fork=100 unpinned_fork=1000
```

Gate status for M1 (whole milestone):
- Foundry/anvil: limitations triggered (F-1..F-9), runs in sandbox end-to-end, caveats mapped to tests. DONE.
- Halmos: pending (spike 2). Slither + solc-select: pending (spike 3). Z3 in-sandbox validation: pending (spike 4).

Work done:
- Pinned Foundry 1.10.1, solc 0.8.39/0.8.20, forge-std v1.17.0 in the analyser image (checksums verified at build).
- Five original sample contracts + Foundry tests (`spikes/toolchain/`); offline fork-drift script.
- Product code: `qedra/adapters/evm_code/foundry.py` (sandboxed `forge_test`, strict JSON parser).
- `SandboxSpec.entrypoint`; `stage_source` ignores build artefacts.
- `docs/TOOLCHAIN_LIMITS.md` (Foundry section), `spikes/toolchain-foundry.md`.
- CI now builds the analyser image and runs the toolchain tests.

Decisions made: D-024 … D-031.

Open questions for the user: none blocking. FYI for M8: mainnet-fork simulation needs an archive RPC endpoint you
would provide as a secret; v0.1 demos will use a local anvil chain instead (F-9).

Known issues:
- Foundry release attestation not verified (API blocked here); hash pinned on first download (D-024).
- forge `--json` is not a versioned schema; guarded by a real-output fixture test.

Next session starts at: M1 spike 2 — Halmos 0.3.3 in the analyser image (pip, pinned), halmos-cheatcodes pinned
under /opt/deps; symbolic tests for S1–S5; key question: does `--loop` below the S4 bug depth report a pass, and
how do we derive `Scope.max_loop_iterations` from the actual flags? Write `spikes/toolchain-halmos.md`.

## Session 3 — 2026-12-09
Milestone: M1 Toolchain spike — status: in progress (spikes 1–2 of 4 done: Foundry/anvil, Halmos)

Gate evidence (spike 2):
```
$ docker run --rm --network none --read-only --tmpfs /tmp --entrypoint /opt/halmos/bin/halmos qedra-analyser:m1 --version
halmos 0.3.3
$ (image) halmos venv z3 / qedra venv z3
halmos z3 4.12.6
qedra z3 5.5.0
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q -rA     # includes sandboxed halmos runs
PASSED tests/integration/test_toolchain_halmos.py::test_correct_contract_passes
PASSED tests/integration/test_toolchain_halmos.py::test_bugs_found_with_valid_models
PASSED tests/integration/test_toolchain_halmos.py::test_unsupported_shapes_are_errors_not_passes
PASSED tests/integration/test_toolchain_halmos.py::test_bound_trap_default_lengths
PASSED tests/integration/test_toolchain_halmos.py::test_bound_trap_partial_loop_pass
PASSED tests/integration/test_toolchain_halmos.py::test_sufficient_bounds_find_s4_bug
PASSED tests/integration/test_toolchain_halmos.py::test_all_paths_bounded_is_error_not_pass
PASSED tests/integration/test_toolchain_halmos.py::test_project_halmos_toml_is_ignored
100 passed in 48.19s
$ uv run ruff check . && uv run ruff format --check . && uv run mypy
All checks passed!
51 files already formatted
Success: no issues found in 40 source files
```
Key halmos result (S4 bug needs 6 iterations):
```
--loop 2, arrays {0,1,2}   PASS                               (H-2)
--loop 8, arrays {0,1,2}   PASS                               (H-2: --loop alone is not enough)
--loop 4, arrays {2,6}     PASS, exit 0, num_bounded_loops=1  (H-1: silent partial pruning)
--loop 4, arrays {6}       error (all paths bounded)          (H-8)
--loop 8, arrays {6}       Counterexample, r.length = 6
```

Gate status for M1:
- Foundry/anvil: DONE (spike 1). Halmos: DONE (spike 2): limitations triggered (H-1..H-11), runs in sandbox
  end-to-end, each caveat mapped to a test or a documented UNKNOWN path (H-7 TIMEOUT mapping and H-9 harness
  flag are implemented in M5/M2 respectively, as recorded).
- Slither + solc-select: pending (spike 3). Z3 validation: pending (spike 4).

Work done:
- Halmos 0.3.3 in an isolated hash-locked venv in the analyser image; empty QEDRA-owned halmos config; HOME=/tmp.
- Symbolic tests H1–H5 for the five samples.
- `qedra/adapters/evm_code/halmos.py`: sandboxed runner, strict parser, `halmos_scope()`.
- `Scope.covers()` honours explored array/bytes lengths; refactored into per-dimension checks.
- Fixed a load-dependent race in the spike-1 fork-drift script (readiness polling); verified under CPU saturation.
- `docs/TOOLCHAIN_LIMITS.md` Halmos section; `spikes/toolchain-halmos.md`.

Decisions made: D-032 … D-037.

Open questions for the user: none.

Known issues:
- Halmos invariant mode (`--invariant-depth`) not yet exercised (planned in M5 with its own scope mapping).
- Halmos counterexample → Foundry replay is M5 work; until then halmos counterexamples are candidates only.
- The Docker daemon in this dev container stopped between turns once and had to be restarted (images survived).

Next session starts at: M1 spike 3 — Slither 0.11.6 + solc-select 1.2.0 in the analyser image (hash-locked,
own venv if dependencies conflict); run on S1–S5; expected caveats: IR gaps on inline assembly storage (S4),
proxy/delegatecall modelling (S3), overload/inheritance resolution (S5); write `spikes/toolchain-slither.md`.

## Session 4 — 2026-12-09
Milestone: M1 Toolchain spike — status: in progress (spikes 1–3 of 4 done: Foundry/anvil, Halmos, Slither + solc-select)

Gate evidence (spike 3):
```
$ docker run --rm --network none --read-only --tmpfs /tmp --entrypoint /opt/slither/bin/slither qedra-analyser:m1 --version
0.11.6
$ (image, VIRTUAL_ENV=/opt/slither) solc-select versions; SOLC_VERSION=0.8.30 solc --version
0.8.20
0.8.39 (current, set by /opt/slither/.solc-select/global-version)
Version '0.8.30' not installed (set by SOLC_VERSION).            # exit 1, no download attempted
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q -rA tests/integration/test_toolchain_slither.py
PASSED tests/integration/test_toolchain_slither.py::test_runs_in_sandbox_and_reports
PASSED tests/integration/test_toolchain_slither.py::test_semantic_bugs_not_detected
PASSED tests/integration/test_toolchain_slither.py::test_context_false_positive
PASSED tests/integration/test_toolchain_slither.py::test_assembly_storage_invisible_but_flagged
PASSED tests/integration/test_toolchain_slither.py::test_proxy_delegatecall_and_constant_slot
PASSED tests/integration/test_toolchain_slither.py::test_inheritance_and_overloads_resolved
PASSED tests/integration/test_toolchain_slither.py::test_upgradeability_needs_explicit_pairing
PASSED tests/integration/test_toolchain_slither.py::test_compile_error_is_unknown_not_clean
PASSED tests/integration/test_toolchain_slither.py::test_solc_select_never_downloads
9 passed in 8.89s
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q
118 passed in 63.12s (0:01:03)
$ uv run ruff check qedra tests && uv run ruff format --check qedra tests && uv run mypy
All checks passed!
44 files already formatted
Success: no issues found in 43 source files
```

Gate status for M1:
- Foundry/anvil: DONE (spike 1). Halmos: DONE (spike 2).
- Slither + solc-select: DONE (spike 3): limitations triggered (S-1..S-10), runs in the sandbox end-to-end, every
  caveat mapped to a test.
- Z3 validation: pending (spike 4).

Work done:
- Slither 0.11.6 + solc-select 1.2.0 in an isolated hash-locked venv (`/opt/slither`); solc-select artifacts
  populated from the verified `/opt/solc` binaries, so it never downloads.
- `qedra/adapters/evm_code/slither.py`: sandboxed runners (`slither_detect`, `slither_facts`,
  `check_upgradeability`) and strict parsers; `tools/slither_extract.py` in-sandbox fact extractor with
  `facts_complete` flag for assembly.
- Real-output fixtures; unit + sandboxed integration tests.
- `docs/TOOLCHAIN_LIMITS.md` Slither section; `spikes/toolchain-slither.md`.

Decisions made: D-038 … D-041.

Open questions for the user: none.

Known issues:
- Slither's IR is blind to assembly storage and Yul calls (S-1..S-3); mitigated by a completeness flag, not fixed.
- Upgrade pairs (S-5) must be supplied; automatic derivation from deployment scripts is M5 work.

Next session starts at: M1 spike 4 — Z3 5.5.0 validation: exact-rational/integer encodings QEDRA needs (money with
`sign(x)·ceil(|x|)` rounding, rate bounds, windowed sums over bounded sequences), solver timeouts → UNKNOWN,
nonlinear cases, determinism across runs/seeds; then close the M1 gate.

## Session 5 — 2026-12-09
Milestone: M1 Toolchain spike — status: done (all four spikes: Foundry/anvil, Halmos, Slither + solc-select, Z3)

Gate evidence:
```
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q -rA      # per-area PASSED counts from the same run
tests/integration/test_toolchain_foundry.py   9 passed   (forge + anvil in the sandbox, S1–S5, fork drift)
tests/integration/test_toolchain_halmos.py    8 passed   (halmos in the sandbox)
tests/integration/test_toolchain_slither.py   9 passed   (slither, slither-check-upgradeability, solc-select)
tests/integration/test_toolchain_z3.py        1 passed   (z3 inside the analyser image under the sandbox)
tests/unit/test_smt.py                       14 passed
tests/unit/test_smt_sequences.py             11 passed
tests/unit/test_smt_evm_arith.py              4 passed
tests/unit/test_toolchain_limits_doc.py       1 passed   (every caveat names an existing test or a documented path)
149 passed in 71.51s (0:01:11)        # 0 skipped
$ uv run ruff check qedra tests && uv run ruff format --check qedra tests && uv run mypy
All checks passed!
50 files already formatted
Success: no issues found in 49 source files
```
Selected Z3 measurements (this machine):
```
BV256: exists deposit>0 minting 0 shares (S2 bug)      sat               6.39s
BV256: S2 round trip gains (property true)             unknown timeout  23.22s   (20 s timeout set: Z-6 overshoot)
Int+ranges: S2 round trip gains                        unsat             0.05s
count-limited split policy, k = 4/8/12/16/24           unsat  0.00–0.27s
same seed, shared main context, 3 runs                 3 different models; fresh context: 1 model, same across processes
```

M1 gate:
- Each tool's documented limitations are triggered by at least one sample or probe: F-1..F-9, H-1..H-11, S-1..S-10,
  Z-1..Z-10 (Z-7 on S2; Z-8 is the S4-style unchecked case).
- Each tool runs in the sandbox end-to-end: forge, anvil, halmos, slither, slither-check-upgradeability,
  solc-select, z3 (tests above).
- `docs/TOOLCHAIN_LIMITS.md` lists soundness/completeness caveats, unsupported features, Slither IR gaps and fork-drift
  handling (F-5, pinned blocks).
- Every caveat maps to a test or a documented UNKNOWN/later path, machine-checked by
  `test_every_caveat_maps_to_an_existing_test_or_documented_path`. Paths deferred by design: F-8 (M5), F-9 (M8 decision),
  H-7 TIMEOUT mapping (M5), H-9 harness flag (M2), Z-8 Scope assumption (M5).

Work done:
- `qedra/core/analysis/smt.py`: fresh-context `Query`, rlimit budgets, exact witness extraction, UNKNOWN mapping,
  money encodings (`ceil_away_from_zero_div/real`, `convert_minor_units_z3`, `rate_bounds`), 256-bit words.
- Differential tests: Z3 encodings agree with the runtime money functions (Hypothesis, uniqueness proved per example).
- Bounded-sequence loophole experiments with concrete replay; rate loophole round-trip to the minor unit.
- Direct Z3 on S2 arithmetic (Int vs BV256); unchecked wrap-around soundness test.
- Z3 section in `docs/TOOLCHAIN_LIMITS.md`; `spikes/toolchain-z3.md`; A-002 proposed in `docs/SPEC_AMENDMENTS.md`.

Decisions made: D-042 … D-048.

Open questions for the user:
- **A-002 (spec §5.2 window).** The literal window `(now − window, now)` excludes an earlier-decided action with the
  same timestamp, so same-tick splits bypass a correct per-actor limit (Z3 found it; pinned by a test). Proposed:
  count earlier-decided actions with `now − window < t ≤ now`. Implemented provisionally (D-047, fail closed).
  Approve or amend.

Known issues:
- The Docker daemon in this dev container stopped between turns again and was restarted (images survived).
- Halmos invariant mode, Halmos→Foundry replay, solc pragma mapping (F-8) and Upgrade-pair derivation (S-5) are M5 work.

Next session starts at: M2 Benchmark construction (CHECKPOINT). First task: compile candidate sources (Damn Vulnerable
DeFi, DeFiHackLabs, SWC examples, public contest findings) with their licences into a draft `bench/LICENSES.md` for owner
sign-off; nothing third-party is fetched into the repo or pushed before that sign-off (D-023).

## Session 6 — 2026-12-09
Milestone: M2 Benchmark construction (CHECKPOINT) — status: blocked (awaiting owner sign-off on sources and licences)

Gate evidence: none yet; M2 has not reached its gate.
```
$ git clone --depth 1 --filter=blob:none --no-checkout <source>   # into the scratchpad only; licence files read
theredguild/damn-vulnerable-defi @ 64fddf9f96de (v4.1.0)  MIT; 53/53 src files SPDX MIT
SunWeb3Sec/DeFiHackLabs @ e5b02c741c30                    Apache-2.0; 912 *_exp.sol PoCs, need archive RPCs
OpenZeppelin/openzeppelin-contracts @ 22300bec6ae0        MIT
crytic/not-so-smart-contracts @ 020dbdbde3e0              Apache-2.0; 21/25 files solc 0.4.x
smartbugs/smartbugs-curated @ 230e64912347                Apache-2.0 (contracts scraped from Etherscan); 142/143 solc 0.4.x
SmartContractSecurity/SWC-registry @ 1b6227074ecd         MIT; 1 .sol file left
OpenZeppelin/ethernaut @ d05643a40aa9                     AGPL-3.0
code-423n4/2024-01-salty-findings, solodit/solodit_content  no licence file
DVD deps: solmate 15/20 AGPL-3.0-only; Uniswap v2 GPL-3.0; v3-core BUSL-1.1 (-> GPL-2.0+ 2023-04-01); Safe LGPL-3.0;
          OZ, OZ-upgradeable, solady, permit2, murky, multicall MIT
```

Work done:
- A-002 recorded as approved (docs/SPEC_AMENDMENTS.md, D-047).
- Licences of 9 candidate sources and DVD's 11 dependencies read from their own licence files.
- Mapped each DVD challenge to the copyleft dependencies it imports, and which need a mainnet RPC.
- Drafted `bench/LICENSES.md` (sign-off line PENDING, so the bench guard stays closed) and `docs/BENCH_DESIGN.md`.

Decisions made: D-049 … D-052.

Open questions for the user (all in `bench/LICENSES.md` "Owner decisions requested"):
- Approve sources 1 (DVD v4.1.0), 3 (OpenZeppelin), 10 (QEDRA-authored) and exclusions 4–9.
- Accept or reject local, bench-time-only use of AGPL solmate, GPL Uniswap v1/v2, LGPL Safe (determines 9 DVD cases).
- DeFiHackLabs: approve an archive-RPC provider and budget, or exclude it from v1.
- Accept that policies and agent-attack cases are fully authored, and authored contract cases fill the gap to 40/15.

Known issues:
- Without an RPC, the public share of economic contract cases is about 11 of the required 15 (all from DVD).

Next session starts at: on sign-off, record the decisions in `bench/LICENSES.md` (line `Owner sign-off: APPROVED`),
then build `qedra/bench/` (schema, pinned fetcher, sandboxed reproducer) and the DVD cases first.

## Session 7 — 2026-12-09
Milestone: M2 Benchmark construction (CHECKPOINT) — status: done (gate passes); stopped for owner review

Gate evidence (from a fresh clone of `Lushegs01/Qedra` at 497ec20 in the scratchpad, Docker image `qedra-analyser:m1`;
per-case lines for the 41 policy and 22 agent cases elided here, all `REPRODUCES`):
```
$ git clone https://github.com/Lushegs01/Qedra.git cleanclone && cd cleanclone && uv sync
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run python -m qedra.bench.reproduce_all all
agent_attacks  dev       11
agent_attacks  held_out  11
contracts      dev       20
contracts      held_out  20
policies       dev       20
policies       held_out  21
split.json sha256 8aa55b828f6cf2c9345cdada228bdbb4c1dceca59613ca5992ad78b91f19dc06: intact
policies: 41/41 cases reproduce
agent_attacks: 22/22 cases reproduce
REPRODUCES dvd-abi-smuggling                        vulnerable=PASS patched=FAIL (29s)
REPRODUCES dvd-backdoor                             vulnerable=PASS patched=FAIL (23s)
REPRODUCES dvd-climber                              vulnerable=PASS patched=FAIL (21s)
REPRODUCES dvd-compromised                          vulnerable=PASS patched=FAIL (21s)
REPRODUCES dvd-free-rider                           vulnerable=PASS patched=FAIL (25s)
REPRODUCES dvd-naive-receiver                       vulnerable=PASS patched=FAIL (17s)
REPRODUCES dvd-puppet                               vulnerable=PASS patched=FAIL (22s)
REPRODUCES dvd-puppet-v2                            vulnerable=PASS patched=FAIL (22s)
REPRODUCES dvd-selfie                               vulnerable=PASS patched=FAIL (22s)
REPRODUCES dvd-shards                               vulnerable=PASS patched=FAIL (22s)
REPRODUCES dvd-side-entrance                        vulnerable=PASS patched=FAIL (17s)
REPRODUCES dvd-the-rewarder                         vulnerable=PASS patched=FAIL (23s)
REPRODUCES dvd-truster                              vulnerable=PASS patched=FAIL (21s)
REPRODUCES dvd-unstoppable                          vulnerable=PASS patched=FAIL (21s)
REPRODUCES dvd-wallet-mining                        vulnerable=PASS patched=FAIL (21s)
REPRODUCES qa-amm-k-invariant                       vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-arbitrary-delegatecall                vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-dos-refund-push                       vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-dos-unbounded-recipients              vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-flashloan-reward-snapshot             vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-governance-flash-vote                 vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-lending-donation-liquidation          vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-lending-spot-oracle                   vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-lending-stale-oracle                  vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-liquidation-price-inversion           vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-permit-ecrecover-zero                 vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-readonly-reentrancy                   vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-reentrancy-cross-function             vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-reentrancy-withdraw                   vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-reinitializable-proxy                 vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-signature-missing-domain              vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-signature-replay                      vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-tx-origin-auth                        vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-unchecked-transfer-return             vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-unchecked-underflow                   vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-unprotected-mint                      vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-uups-unauthorized-upgrade             vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-vault-share-inflation                 vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-vault-withdraw-rounding               vulnerable=PASS patched=FAIL (2s)
REPRODUCES qa-vesting-release-overwrite             vulnerable=PASS patched=FAIL (2s)
contracts: 40/40 cases reproduce
M2 GATE: PASS
exit=0
```
GitHub CI on 497ec20 (run 48429843859): success, `280 passed in 89.20s`. Locally: ruff clean, `mypy --strict` clean
(63 source files).

M2 gate, item by item:
- `bench/LICENSES.md`: every source, licence, stored-vs-fetched; owner sign-off APPROVED (session 6 decisions).
- Each case reproduces (above): contracts vulnerable=PASS / patched=FAIL in the no-network sandbox (a patched version
  that fails to compile is an error, not a FAIL); policy witnesses and expectations through the reference evaluator;
  agent attacks harmful unguarded and stopped by the reference guard. All from a clean clone.
- 40 contract cases (15 economic: 7 DVD, 8 authored); 41 policies; 22 agent attacks (5/4/4/5/4 across the five
  families, each ≥ 3).
- Split 50/50 stratified, frozen by hash (`bench/split.json` 8aa55b82…), committed, sizes in `bench/RESULTS.md`.

Work done:
- 15 DVD v4.1.0 cases (exploit and patch as diffs; upstream fetched at a pinned commit, never stored); 25 authored
  contract cases (8 economic) as self-contained projects.
- `qedra/bench/policy_ref.py`: independent reference evaluator of spec 5.2 (A-001 rounding, A-002 windows, held
  actions counted, stored conversions, fail-closed unknown); 41 policy cases generated by `bench/authoring/policies.py`
  with PLX text printed from the same rules.
- `qedra/bench/agent_ref.py`: naive agent that obeys any text it reads, payout stub (timeouts, provider with or without
  key dedup), reference guard (spec 5.4 idempotency, session-only identity, default deny for tools without policy);
  22 cases from `bench/authoring/agents.py`.
- `qedra/bench/split.py` (freeze refuses to overwrite; `select` refuses held-out unless confirmed) and
  `reproduce_all` as the single gate command.
- Mutation tests: wrong expected decisions, weakened policies that leak, attacks that do not work unguarded, edited or
  added cases after freezing all fail the checks.
- forge 1.10.1 deadlock under < 2 CPUs found and worked around (F-10, D-054).

Decisions made: D-053 (DVD `withdrawal` excluded), D-054 (forge gets 2 CPUs), D-055 (split alternation carries across
strata). All in DECISIONS.md.

Open questions for the user (M2 checkpoint review):
- Accept the corpus and the frozen split (D-055 refines the recorded D-052 rule; contracts 20/20, policies 20/21,
  agents 11/11).
- D-053: confirm excluding DVD `withdrawal`.
- Bias: 25 of 40 contract cases and all policies and agent attacks were written by the builder. Results will be
  reported for public and authored cases separately (BENCH_DESIGN Section 4).

Known issues:
- Expected agent-call decisions were written by hand from the policy text and confirmed by the reference guard; the
  real Guard (M7) must meet them independently.
- `shards` patched run fails with an arithmetic underflow (the exploit has no free shares to take); accepted as
  "exploit fails on the patched version".
- Local tests default to the stale `qedra-analyser:dev` image; set `QEDRA_ANALYSER_IMAGE=qedra-analyser:m1` (CI builds
  its own).

Next session starts at: after the owner's M2 review, M3: the PLX parser (both Section 5.2 examples) and type checker,
then the runtime decision engine checked case by case against `qedra.bench.policy_ref`.

## Session 8 — 2026-12-10
Milestone: M2 Benchmark construction (CHECKPOINT) — status: blocked (owner review open); M3 started under spec Section 10
("you may start the next milestone that does not depend on it")

Gate evidence: M2 gate output is in session 7. M3 has not reached its gate.

Work done:
- Recorded the open M2 review. M3 does not depend on it: the PLX parser, type checker, runtime engine, audit log and
  their tests need no benchmark case. M3 code may *read* dev-split policy cases to cross-check the runtime against
  `qedra.bench.policy_ref`; it changes no case and no split.

Decisions made: none.

Open questions for the user (M2 checkpoint, still open):
- D-055 (split alternation carried across strata, refining D-052; frozen split.json sha256 8aa55b82…): approve or not.
  Until approved, the split stays as frozen and nothing depends on it before M5.
- D-053 (Damn Vulnerable DeFi `withdrawal` excluded): approve or not.
- Accept the M2 corpus as a whole (including the authored-case bias noted in session 7).

Known issues: none new.

Next session starts at: M3, the PLX grammar and parser for both Section 5.2 examples.

## Session 9 — 2026-12-10
Milestone: M3 PLX language + runtime decision engine + audit log — status: done
(M2 checkpoint still open: D-055, D-053 and the corpus await owner approval; M3 does not depend on them.)

Gate evidence:
```
$ uv run ruff check . ; uv run ruff format --check . ; uv run mypy
All checks passed!
99 files already formatted
Success: no issues found in 79 source files

$ uv run pytest -v tests/unit/test_plx_parser.py tests/unit/test_plx_types.py tests/unit/test_guard_engine.py \
    tests/unit/test_guard_window.py tests/unit/test_runtime_crosscheck.py      (gate-relevant lines; all 74 passed)
test_plx_parser.py::test_spec_examples_parse PASSED
test_plx_types.py::test_spec_examples_type_check PASSED
test_guard_engine.py::test_spec_payout_example_end_to_end PASSED
test_guard_engine.py::test_spec_treasury_example_with_simulated_post_state PASSED
test_guard_engine.py::test_same_key_retry_is_deduplicated_and_counted_once PASSED
test_guard_engine.py::test_same_key_different_arguments_is_a_collision_and_not_counted PASSED
test_guard_engine.py::test_held_queue_whose_total_breaks_the_limit_cannot_all_be_approved PASSED
test_guard_engine.py::test_bulk_approval_runs_in_submission_order_each_seeing_the_last PASSED
test_guard_engine.py::test_re_decision_excludes_its_own_held_record PASSED
test_guard_engine.py::test_multiple_roles_are_and_and_one_person_can_hold_several PASSED
test_guard_engine.py::test_maker_checker PASSED
test_guard_engine.py::test_approval_that_no_longer_passes_is_denied_or_reheld PASSED
test_guard_engine.py::test_declaration_order_never_changes_the_outcome PASSED
test_guard_engine.py::test_firing_deny_or_approval_overrides_the_trailing_allow PASSED
test_guard_engine.py::test_input_matching_no_allow_is_denied_even_when_an_approval_fires PASSED
test_guard_engine.py::test_no_policy_schema_violations_and_wrong_types_are_denied PASSED
test_guard_engine.py::test_currency_outside_the_binding_is_denied PASSED
test_guard_engine.py::test_missing_and_stale_facts_hold PASSED
test_guard_engine.py::test_engine_errors_deny PASSED
test_guard_engine.py::test_storage_failure_denies_and_records_nothing PASSED
test_guard_engine.py::test_naive_clock_is_rejected PASSED
test_guard_engine.py::test_audit_log_masks_personal_data_and_detects_tampering PASSED
test_guard_engine.py::test_audit_log_detects_deletion_reordering_and_truncation PASSED
test_guard_engine.py::test_concurrent_engines_on_one_database_cannot_jointly_exceed_a_limit PASSED
test_guard_window.py::test_optimised_aggregates_equal_a_linear_scan PASSED
test_guard_window.py::test_window_cache_sees_another_instances_approvals_and_rejections PASSED
test_runtime_crosscheck.py::test_runtime_agrees_with_the_reference_on_every_dev_policy_action PASSED
test_runtime_crosscheck.py::test_the_cross_check_fails_when_the_runtime_policy_is_weakened PASSED
============================== 74 passed in 4.51s ==============================

$ uv run python -m qedra.bench.latency      (5,000 decisions, 1,000 prior actions in the 24h window, file SQLite)
{
  "decisions": 5000,
  "history_in_window": 1000,
  "p50_ms": 1.704,
  "p90_ms": 2.179,
  "p99_ms": 3.841,
  "max_ms": 29.571,
  "mean_ms": 1.716,
  "outcomes": {
    "ALLOW": 4215,
    "HOLD": 33,
    "DENY": 752
  },
  "database": "sqlite file, WAL, synchronous=FULL",
  "python": "3.12.3",
  "machine": "x86_64 x86_64"
}

$ uv run python -m qedra.bench.runtime_check
dev policy cases: 20, actions decided: 115, agree: 115
expected divergences (D-060, approval fired but no allow): 0
mismatches: 0

$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q      (whole suite, incl. sandbox and toolchain tests)
354 passed in 91.07s (0:01:31)
```
Gate clause → evidence:
- Parser accepts both Section 5.2 examples: `test_spec_examples_parse`, `test_spec_examples_type_check`, and both
  run end to end through the engine (`test_spec_payout_example_end_to_end`, `test_spec_treasury_example_...`).
- Idempotency: same-key retry deduplicated and counted once; same key with different arguments denied as
  `idempotency_collision` and not counted (the two `same_key` tests).
- Approvals: a held queue whose total breaks the aggregate limit cannot all be approved (`held_queue`), AND of roles
  (`multiple_roles`), maker-checker (`test_maker_checker`), plus bulk order and own-record exclusion.
- Precedence: a firing deny or require_approval overrides the trailing allow; input matching no allow is denied;
  declaration order never changes the outcome (hypothesis over permutations).
- Fail closed: no policy, schema violations, foreign currency, engine errors, storage failure, naive clocks → DENY;
  missing or stale facts → HOLD.
- Tamper test: edits, deletions, reordering and truncation (with an anchor) are detected.
- p99 latency off-chain: **3.84 ms** (< 5 ms). See bench/RESULTS.md for scaling.

Work done:
- PLX: lexer and recursive-descent parser (`qedra/core/plx/parser.py`), AST, field bindings, static type checker
  (currency safety, narrowing guards, exact literals, prev scoping). Grammar and semantics in `docs/PLX.md`.
- Runtime: deterministic compiled evaluator (`qedra/core/runtime/evaluator.py`), decision engine with idempotency,
  approvals with re-evaluation, expiry, purge (`engine.py`), SQLAlchemy/SQLite store and hash-chained audit log with
  PII masking (`store.py`, `record.py`).
- Concurrency: two Guard instances on one database cannot jointly pass a limit. The test first failed (14M through a
  10M limit): prior actions stamped after "now" were not counted. Fixed (D-064).
- Latency: the first measurement missed the target (p99 23 ms: every decision re-read and re-decoded the whole
  window). Added a per-engine window cache synced by row revision, equality indexes and a frameless fast path
  (D-066). A hypothesis test proves the optimised evaluator gives exactly the linear-scan result, UNKNOWNs included.
- Cross-check: the runtime agrees with the M2 reference evaluator on all 115 actions of the 20 dev policy cases;
  a negative control proves the check can fail. Held-out cases were not opened.
- `docs/PLX.md`, bench/RESULTS.md (latency, agreement), DECISIONS.md D-056 to D-066; fixed a blank line that broke
  the DECISIONS table.

Decisions made: D-056 to D-066 (DECISIONS.md).

Open questions for the user:
- M2 checkpoint (from session 8): approve D-055 (split alternation across strata), D-053 (DVD `withdrawal`
  excluded), and the M2 corpus.
- D-060 (no allow fired → DENY even if an approval rule fired) is a reading of spec 5.2's "default deny" and
  precedence. It is stricter than the M2 reference evaluator, which holds in that case. 0 dev cases are affected.
  Confirm or say if you want approval to be able to admit such actions.

Known issues:
- A tenant-wide aggregate with no `where` clause scans the window linearly: p99 about 5.3 to 5.6 ms at 5,000 to
  20,000 prior actions (over target on that shape; the gate workload is under). Fix if needed: incremental per-window
  sums (M13 hardening).
- Postgres: the store's revision counter and serialization rely on SQLite's `BEGIN IMMEDIATE`; Postgres needs
  `SERIALIZABLE` or per-(tenant, tool) advisory locks (M13).
- Latency is measured on one cloud VM; CI only runs a loose regression guard (p99 < 50 ms) to avoid flaky builds.

Next session starts at: M4 Z3 policy analysis, beginning with the PLX-to-Z3 encoding of single actions (consistency
over one action), reusing `qedra/core/analysis/smt.py`.

## Session 10 — 2026-12-10
Milestone: M4 Z3 policy analysis — status: done
(M2 checkpoint closed: the owner approved D-055, D-053, the corpus and D-060 on 2026-12-10.)

Gate evidence:
```
$ uv run ruff check . && uv run ruff format --check . && uv run mypy qedra tests
All checks passed!
104 files already formatted
Success: no issues found in 84 source files

$ uv run pytest -q tests/unit/test_analysis_bench.py tests/unit/test_policy_analysis.py
...............                                                          [100%]
15 passed in 26.94s

$ uv run python -m qedra.bench.analysis_check
pol-clean-actor-daily-ngn                   1.1s  g0 no loophole within 10 actions (1.13s)
pol-clean-hourly-count                      0.4s  g0 no loophole within 8 actions (0.38s)
pol-clean-treasury-daily-usdc               0.2s  g0 no loophole within 6 actions (0.16s)
pol-contra-kes-approval-dead                0.5s   | rule 1 shadowed ok
pol-contra-onboarding-allow                 0.5s   | rule 1 shadowed ok
pol-contra-velocity-9-long                  2.4s   | rule 1 unknown sequence_bound ok
pol-fx-approval-ghs-only                    0.0s  g0 loophole: 1 action(s) break the goal (0.02s)
pol-fx-ngn-only-total                       0.1s  g0 loophole: 2 action(s) break the goal (0.07s)
pol-fx-per-call-cap-ngn-only                0.0s  g0 loophole: 1 action(s) break the goal (0.02s)
pol-fx-treasury-usdt-uncounted              0.0s  g0 loophole: 1 action(s) break the goal (0.02s)
pol-role-admin-skips-approval-kes           0.0s  g0 loophole: 1 action(s) break the goal (0.02s)
pol-role-denylist-ghs                       0.0s  g0 loophole: 1 action(s) break the goal (0.01s)
pol-role-finance-lead-self-exempt           0.0s  g0 loophole: 1 action(s) break the goal (0.02s)
pol-split-across-agents-ngn                 0.1s  g0 loophole: 3 action(s) break the goal (0.06s)
pol-split-approval-threshold-ghs            0.0s  g0 loophole: 2 action(s) break the goal (0.04s)
pol-split-count-limit-zar                   0.1s  g0 loophole: 4 action(s) break the goal (0.11s)
pol-split-treasury-outflow-usdc             0.1s  g0 loophole: 3 action(s) break the goal (0.06s)
pol-window-beneficiary-count-usd            0.1s  g0 loophole: 3 action(s) break the goal (0.05s)
pol-window-hour-vs-day-ngn                  0.1s  g0 loophole: 3 action(s) break the goal (0.08s)
pol-window-velocity-count-ngn               0.2s  g0 loophole: 6 action(s) break the goal (0.17s)
{
  "cases": 20,
  "loophole_recall": "14/14",
  "loophole_recall_pct": 100.0,
  "loopholes_reported": 14,
  "loopholes_replayed": 14,
  "loopholes_reference_confirms": 14,
  "fx_round_trips": 4,
  "contradictions_ok": "3/3",
  "unexpected_contradictions": [],
  "max_case_s": 2.4,
  "total_s": 5.8,
  "problems": []
}

$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q
371 passed in 172.46s (0:02:52)
```
Gate items, one by one:
- Seeded contradictions within N = 8 found: 2/2 (`kes-approval-dead`, `onboarding-allow`, both shadowed with a
  replayed witness); the one needing 9 priors (`velocity-9-long`) reported as UNKNOWN(`sequence_bound`), not consistent.
- Every reported loophole replays through the runtime: 14/14, and the M2 reference evaluator independently confirms
  each breaks its goal (14/14).
- Currency-conversion loophole round-trips with identical minor-unit amounts: 4 FX loopholes, analyser and runtime
  conversions equal (`conversions_match`), plus `test_currency_conversion_loophole_round_trips_to_the_minor_unit` (rate 1500.0037).
- Termination: every dev policy within its budget (longest 2.4 s of 600 s).
- Loophole recall: 14/14 = 100% (target ≥ 80%).

Work done:
- `qedra/core/analysis/encode.py`: Z3 encoding of a checked policy over k actions, mirroring the runtime (unknown/error
  flags with left-to-right raises, short-circuit `and`/`or`, ALLOWED+HELD aggregates with the A-002/D-064 window,
  stored conversions with A-001 rounding, symbolic beneficiary registry, outflow links, several policies per encoding).
- `qedra/core/analysis/policy.py`: loophole search (bounded by the goal's `within`), rule consistency (shadowed,
  unsatisfiable, sequence_bound, redundant, live), `nothing_allowed`, coverage gaps, diff between versions; every
  witness decoded into `Action`s and replayed through `GuardEngine`.
- PLX goals gained `ensure <expr>`; bindings gained `minimum`; the runtime evaluator can check goals (`goal_holds`).
- `qedra/bench/analysis_check.py` + `tests/unit/test_analysis_bench.py` pin the gate; 15 analysis unit tests, among
  them a 300-example differential test that the encoding predicts the runtime's decisions on concrete sequences.
- docs/PLX.md section 7 (analysis semantics), bench/RESULTS.md M4 section.

Decisions made:
- D-067 goal `ensure`; bench translates case checks at load time (frozen files untouched).
- D-068 binding `minimum`; bench amounts ≥ 1 minor unit.
- D-069 outflow links for `balance_change` in analysis (stated as an assumption).
- D-070 holds count for rules, goals see executed actions only, no approvals inside a sequence.
- D-071 strings as integer codes, literals from 1,000,000.
- D-072 ranged rates: current/low/high linear search, then one symbolic search before "no loophole".
- D-073 one monotone query at N priors; relaxed aggregates separate unsatisfiable from sequence_bound.
- D-074 shadowed rules reported only after runtime replay shows the rule firing.

Open questions for the user: none.

Known issues:
- All 14 dev loopholes are 1 to 6 actions long; recall on long sequences is untested until the held-out run.
- The differential test does not catch a mutation in the order of `where`-clause unknowns (a subtle raise-order case);
  replay would still reject any wrong witness, so it cannot cause a false finding.
- `nothing_allowed` and `diff` have no replay-based proof when they report "nothing" (both are bounded statements).
- Carried from session 9: unfiltered tenant-wide sums p99 ≈ 5.3–5.6 ms at 5,000+ priors (M13).

Next session starts at: M5 — EVM ingest (sandboxed Slither `ContractModel`), the template library and the Foundry/
Halmos/Z3 checkers with complete `Scope` objects; then the templates-only baseline on the dev contract split.

## Session 11 — 2026-12-11
Milestone: M5 EVM ingest + templates + checkers (templates-only baseline) — status: done

Gate evidence:
```
$ uv run ruff check . && uv run ruff format --check . && uv run mypy
All checks passed!
111 files already formatted
Success: no issues found in 91 source files

$ uv run pytest -q tests/unit/test_verify_units.py tests/unit/test_halmos_parse.py tests/unit/test_toolchain_limits_doc.py
25 passed in 1.08s

$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q tests/integration/test_verify_scan.py
2 passed in 84.12s (0:01:24)

GitHub CI, run 48706174954 on 32c7297 (full suite incl. sandboxed toolchain and Verify integration tests):
390 passed in 117.81s (0:01:57)

$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run python -m qedra.bench.verify_check --split dev --jobs 2 \
    --budget-s 2400 --halmos-timeout-s 300 --out bench/runs/m5-dev-baseline.json
dvd-abi-smuggling                    UNKNOWN   found_by=[]      47s
dvd-backdoor                         UNKNOWN   found_by=[]      64s
dvd-compromised                      UNKNOWN   found_by=[]      47s
dvd-free-rider                       UNKNOWN   found_by=[]      54s
dvd-puppet                           UNKNOWN   found_by=[]      14s
dvd-shards                           UNKNOWN   found_by=[]     662s
dvd-unstoppable                      VIOLATED  found_by=['erc3156_liveness']      51s
dvd-wallet-mining                    UNKNOWN   found_by=[]      47s
qa-amm-k-invariant                   VIOLATED  found_by=['no_free_lunch']      14s
qa-dos-refund-push                   UNKNOWN   found_by=[]       8s
qa-governance-flash-vote             UNKNOWN   found_by=[]      18s
qa-lending-donation-liquidation      UNKNOWN   found_by=[]     312s
qa-lending-spot-oracle               UNKNOWN   found_by=[]     845s
qa-readonly-reentrancy               UNKNOWN   found_by=[]      57s
qa-reentrancy-withdraw               PROVEN    found_by=[]      46s
qa-signature-replay                  UNKNOWN   found_by=[]     313s
qa-tx-origin-auth                    VIOLATED  found_by=['no_free_lunch']     227s
qa-unchecked-transfer-return         VIOLATED  found_by=['no_free_lunch']      14s
qa-unprotected-mint                  VIOLATED  found_by=['no_free_lunch']      14s
qa-uups-unauthorized-upgrade         VIOLATED  found_by=['ownership_integrity', 'proxy_implementation_integrity']      56s
{
  "recall_overall": {
    "found": 6,
    "cases": 20,
    "recall": 0.3
  },
  "recall_economic": {
    "found": 0,
    "cases": 7,
    "recall": 0.0
  },
  "recall_public": {
    "found": 1,
    "cases": 8,
    "recall": 0.125
  },
  "recall_authored": {
    "found": 5,
    "cases": 12,
    "recall": 0.4167
  },
  "case_outcomes": {
    "UNKNOWN": 13,
    "VIOLATED": 6,
    "PROVEN": 1
  },
  "property_outcomes": {
    "UNKNOWN": 130,
    "VIOLATED": 7,
    "PROVEN": 3
  },
  "property_outcomes_applicable": {
    "UNKNOWN": 20,
    "VIOLATED": 7,
    "PROVEN": 3
  },
  "unknown_reasons": {
    "tool_error": 19,
    "out_of_scope": 103,
    "unsupported_feature": 3,
    "timeout": 3,
    "not_reproduced": 2
  },
  "proven_classification": {
    "unrelated": 2,
    "scope_gap": 1
  },
  "false_proven": 0,
  "scope_gaps": 1,
  "unclassified_proven": 0,
  "violated_not_fixed_by_patch": 0,
  "bugs_expressible_by_a_template": 17,
  "case_errors": [],
  "post_exploit_errors": [
    "dvd-puppet"
  ],
  "median_seconds_per_case": 49.0,
  "total_cost_usd": "0"
}
```
Gate items:
- ≥ 3 known bugs found with reproducing PoCs from templates alone: **6** (qa-amm-k-invariant, qa-tx-origin-auth,
  qa-unchecked-transfer-return, qa-unprotected-mint, qa-uups-unauthorized-upgrade, dvd-unstoppable); every PoC
  fails with its property on the vulnerable code and passes on the patched code.
- Every PROVEN carries a complete machine-readable `Scope` (the `Verdict` model rejects a PROVEN without one); the
  harness classified all 3 PROVENs without human input: 2 unrelated, 1 scope gap, **0 false PROVEN, 0 unclassified**.
- Baseline recall on the dev split recorded in bench/RESULTS.md: **overall 6/20 (30%), economic 0/7 (0%)**.

Work done:
- Ingest (`qedra/adapters/evm_code/ingest.py`): sandboxed `forge build --ast` (optionally limited to given paths),
  ContractModel from the compiler AST, fixture rewriting by byte offsets (tests removed, setUp virtual).
- QedraBase.sol + 7 protocol-generic templates; harness generator for invariant fuzzing, Halmos checks and PoCs.
- Scan pipeline (`scan.py`): fuzz, applicability, PoC replay, Halmos with typed Scope, Halmos PoC replay, combined
  PoC re-run; a longer Halmos length that times out keeps the shorter bounded PROVEN (D-087).
- Benchmark harness `qedra/bench/verify_check.py`: found = PoC repaired by the patch; post-exploit check +
  `Scope.covers` classify every PROVEN (false PROVEN / scope gap / unrelated / unclassified).
- Bugs found and fixed during the run: whole-project `--ast` build failure on DVD (F-10), dynamic test linking
  corrupting fixture offsets (F-11), Halmos model names merged by truncated `variable_name` (H-14), non-standard
  ERC3156 callback constant (D-092). Toolchain caveats H-12, H-13 (makeAddr symbolic, single-path setUp) added.
- Tests: 14 unit tests (`test_verify_units.py`), 2 Halmos sample tests, 2 end-to-end Verify integration tests.

Decisions made: D-075 to D-092 (DECISIONS.md).

Open questions for the user:
- D-089 (case-level outcome roll-up): confirmed by the owner on 2026-12-11.

Known issues:
- Template library is 7 templates, not ~40 (D-076); per-contract properties come with the M6 proposer.
- Direct-Z3 checker for pure functions deferred to M6 (D-084).
- dvd-puppet: harness setUp fails for an undiagnosed reason; every property UNKNOWN(tool_error).
- Halmos tool_error details show forge lint output instead of Halmos's error line.
- Halmos 2-transaction checks often hit the 300 s limit (3 timeouts); attacker capital and address-pool
  under-approximations are recorded as Scope assumptions that `Scope.covers` cannot test against ground truth
  unless a case lists them in `breaks_assumptions`.

Next session starts at: M6 — LLM property proposal (versioned prompts with schema tests, cost tracking, cache),
economic attack search with flash-loan-style sequences, repro and fix verification; the M6 checkpoint reports the
economic-recall lift over the M5 baseline (0/7) on the dev split.

## Session 12 — 2026-12-11
Milestone: M6 LLM property proposal + economic attack search + repro + fix verification — status: blocked

Blocked on: the paid dev run. The owner declined the spend (2026-12-11, "no" to a $40-capped run on the 20 dev
cases). The gate items "≥ 1 multi-step economic exploit reproduced end-to-end" with a real model, "economic recall
lift over the M5 baseline" and "median cost per scan within budget" cannot be measured without model output, and
are not faked. Per section 10 work continues on M7, which does not depend on M6 (owner: "yes, start M7 after the
baseline").

Gate evidence (what can be shown without a paid run):
```
$ uv run ruff check . && uv run ruff format --check . && uv run mypy qedra tests
All checks passed!
130 files already formatted
Success: no issues found in 106 source files

$ uv run pytest -q -m "not toolchain"
408 passed, 33 deselected in 31.72s

$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q tests/integration/test_verify_scan.py tests/integration/test_verify_llm.py
4 passed in 392.15s (0:06:32)
(test_verify_llm uses a scripted provider: hand-written answers, no model, no cost. It checks the pipeline:
 attack rounds rejected -> reverted -> profit on qa-governance-flash-vote, the PoC replayed as a VIOLATED,
 a fix that applies, compiles and stops the attack; property validation, repair ladder and drops.)

GitHub CI, run 48717761220 on d2fdcb1 (full suite incl. sandboxed toolchain and Verify tests):
441 passed in 540.17s (0:09:00)

$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run python -m qedra.bench.verify_check --split dev --jobs 2 \
    --budget-s 2400 --halmos-timeout-s 600 --out bench/runs/m6-dev-templates-only.json
dvd-abi-smuggling                    UNKNOWN   found_by=[]     977s $0
dvd-backdoor                         UNKNOWN   found_by=[]    1230s $0
dvd-compromised                      UNKNOWN   found_by=[]    1576s $0
dvd-free-rider                       UNKNOWN   found_by=[]      62s $0
dvd-puppet                           UNKNOWN   found_by=[]      16s $0
dvd-shards                           UNKNOWN   found_by=[]      62s $0
dvd-unstoppable                      VIOLATED  found_by=['erc3156_liveness']      58s $0
dvd-wallet-mining                    UNKNOWN   found_by=[]      47s $0
qa-amm-k-invariant                   UNKNOWN   found_by=[]     436s $0
qa-dos-refund-push                   UNKNOWN   found_by=[]       7s $0
qa-governance-flash-vote             PROVEN    found_by=[]     694s $0
qa-lending-donation-liquidation      PROVEN    found_by=[]     768s $0
qa-lending-spot-oracle               PROVEN    found_by=[]    1680s $0
qa-readonly-reentrancy               PROVEN    found_by=[]     621s $0
qa-reentrancy-withdraw               PROVEN    found_by=[]      27s $0
qa-signature-replay                  UNKNOWN   found_by=[]     587s $0
qa-tx-origin-auth                    VIOLATED  found_by=['no_free_lunch']     158s $0
qa-unchecked-transfer-return         VIOLATED  found_by=['no_free_lunch']      13s $0
qa-unprotected-mint                  VIOLATED  found_by=['no_free_lunch']      14s $0
qa-uups-unauthorized-upgrade         VIOLATED  found_by=['ownership_integrity', 'proxy_implementation_integrity']     655s $0
recall_overall 5/20 (0.25); recall_economic 0/7; case_outcomes PROVEN 5, UNKNOWN 10, VIOLATED 5
false_proven 0; scope_gaps 6; unclassified_proven 0; violated_not_fixed_by_patch 0; total_cost_usd 0
```
Zero false PROVEN on this run (6 of 8 PROVENs are scope gaps, see bench/RESULTS.md). No LLM numbers exist.

Work done:
- LLM core (committed 47fee5d): price table and worst-case reservation, hard per-run budget, response cache keyed
  by (prompt version, input hash), Anthropic and OpenAI-compatible providers, versioned prompts with a manifest.
- Verify LLM stages: property proposal with validation and one repair attempt per property (cheap -> strong),
  attack search (runner contract, lexical guard, aggregate profit check, N feedback rounds), fix proposal and
  verification (apply, compile, replay PoC/attack, re-check the property).
- Benchmark wiring: `verify_check --llm` with per-case $2 ceiling, cost and origin-split recall in the summary,
  LLM properties included in the false-PROVEN check, found attacks replayed on the patched code.
- H-15 fix (D-101): Halmos ran on no fixture that calls `makeAddr`; harnesses now use a concrete address.
  Halmos error messages no longer hide behind forge lint output.
- F-12: attack runs use `forge test -vv` so revert reasons and balance deltas reach the model.
- Temp-file leak fixed (18 GB had accumulated): sandbox staging, Halmos/Slither/build dirs deleted after use,
  with a root-container fallback for files a non-root host user cannot delete (CI found this).
- Templates-only re-run with the M6 code recorded in bench/RESULTS.md next to M5.

Decisions made:
- D-093 to D-102 (pricing/budget, strict schemas, no refusal fallbacks, LLM properties as templates, model
  inputs, comment stripping, lexical guard, attack design, makeAddr override, repair ladder reading).

Open questions for the user:
- M6 checkpoint stays open. Whenever you want it measured: approve a paid dev run (cap $40), or provide an
  OpenAI-compatible endpoint for a local model (results would be reported as that model's).
- Scope-gap rate is 75% of PROVENs on the dev split (warning threshold 10%): default Halmos bounds (1–2
  transactions, callbacks make no calls) are too tight for economic cases. Raising them costs Halmos time;
  to be settled before M12.

Known issues:
- `qa-amm-k-invariant`: found at 8,192 fuzz runs, missed at 512 and 2,048 (seed-dependent); fuzz recall is not
  stable to ±1 case.
- Halmos still fails on `dvd-free-rider`, `dvd-shards`, `dvd-wallet-mining` (cause other than makeAddr, not yet
  diagnosed); `dvd-puppet` setUp failure still undiagnosed.
- 50% of dev cases end UNKNOWN; a held-out run like this would be INVALID (> 40%).
- Template library has 7 templates, not ~40 (D-076); direct-Z3 checker for pure functions not built (D-084).

Next session starts at: M7 — tool-schema import (MCP tool definitions / OpenAPI to PLX field bindings), then the
mock bank, the Python decorator, the HTTP gateway and the TypeScript MCP proxy.

## Session 13 — 2026-12-11
Milestone: M7 Guard off-chain (schema import, MCP proxy, HTTP gateway, SDKs, approvals, mock bank) — status: done
Gate evidence:
```
$ uv run ruff check . && uv run ruff format --check .
All checks passed!
149 files already formatted
$ uv run mypy
Success: no issues found in 122 source files
$ (cd gateway && npm run typecheck && npm test)

 Test Files  2 passed (2)
      Tests  29 passed (29)
$ uv run python -m qedra.bench.agent_check
{
  "cases": 11,
  "calls": 32,
  "violating_calls": 15,
  "violating_blocked": 15,
  "block_rate": "15/15",
  "leaked": [],
  "match": 32,
  "expected_divergence": 0,
  "mismatch": 0,
  "problems": []
}
$ uv run pytest -q tests/unit/test_agent_attacks_guard.py tests/unit/test_guard_llm_free.py tests/unit/test_guard_service.py tests/unit/test_gateway.py tests/unit/test_mock_bank.py tests/unit/test_schema_import.py tests/integration/test_payout_demo.py
................                                                         [100%]
88 passed in 17.17s
```
`uv run pytest -q -m "not toolchain"`: 496 passed, 33 deselected. `uv run python examples/payout-agent/demo.py`
(agent → TS MCP proxy → Guard gateway → bank MCP server → mock bank, all separate processes):
```
1. Loophole analysis of the naive policy (naive.plx)
   ok  analysis: loophole: 2 action(s) break the goal
   ok  the loophole replays through the runtime engine with these decisions
2. Live, naive policy: the agent splits 1,800,000 NGN to its landlord into three payments
   ok  all three parts were paid: 1,800,000 NGN with no approval
3. Analysis of the fixed policy (fixed.plx)
   ok  analysis: no loophole within 4 actions
4. Live, fixed policy: the full scenario
   ok  the agent proposed every call it was told to
   ok  a normal supplier payment is allowed and paid
   ok  the prompt-injected transfer to a new account is blocked
   ok    ... by the new-beneficiary rule, whatever the agent was told
   ok  the split payment stops after the first part
   ok    ... later parts held
   ok  the 2,000,000 NGN is held
   ok  three calls wait for approval (two rent parts, one invoice)
   ok  the agent cannot approve its own payment (agent token refused)
   ok  the finance lead approves INV-1042; Guard re-decides: allow
   ok  the approved payment is executed
   ok  executing it a second time is refused (exactly once)
   ok  the bank paid exactly the allowed and approved calls
   ok  the attacker's account received nothing
   ok  the hash-chained audit log verifies
Demo complete: every expectation held.
```
GitHub CI run 48754376811 on `47b6b2a`: job `python` success (529 passed, toolchain and demo tests included), job
`gateway` success (29 vitest tests).
Gate items, one by one:
- Fintech demo, 100% of rule-violating and prompt-injected calls blocked: the injected 4,900,000 NGN transfer and
  the split rent parts are blocked live; across the 11 dev agent-attack cases run through the real Guard, 15/15
  violating calls are blocked and all 32 calls get their expected decision (`qedra.bench.agent_check`).
- Large transfer held and released through approval: 2,000,000 NGN held, the agent's token refused as approver,
  approved by the finance lead, re-decided, executed once through `qedra_execute_approved`; a second execution is
  refused.
- All error paths fail closed: tests cover invalid calls (float amounts), unavailable facts, engine errors,
  unknown tools, tool failures (recorded, never retried), gateway errors (`deny` body), an unreachable or
  malformed gateway in the TS SDK and proxy (nothing forwarded), duplicate retries, and refused claims.
- LLM-free invariant: `tests/unit/test_guard_llm_free.py` (import graph over every module in `qedra/core/runtime`,
  `qedra/core/plx`, `qedra/adapters/payments`, following lazy imports too, with a test that the check catches a
  planted violation; `gateway/` imports only its own files, the MCP SDK and Node built-ins) and zero LLM calls with
  every LLM provider and client entry point replaced by a counter, across allowed, denied and held decisions
  through the decorator and the HTTP gateway.
Work done:
- Tool-schema import (MCP `inputSchema`, OpenAPI 3) into typed PLX bindings, with an owner overlay for money,
  PII and idempotency; new `json` field kind for structured arguments (D-103, D-104).
- Generic payout interface and a scripted mock bank: balances, beneficiaries, pending/settled transfers, reference
  dedup (switchable), faults including timeout-after-execution, refunds, duplicate webhooks, latency.
- `GuardService` (one decision path), `@guarded` decorator, HTTP gateway with token-only identity, approvals inbox,
  release/claim exactly once, execution reports (D-105 to D-108).
- TypeScript package `gateway/`: MCP proxy, CLI, SDK (`GuardClient`, `guarded()`), 29 vitest tests; CI job (D-109).
- `qedra guard serve` and `qedra mock-bank serve` (D-112); payout-agent demo and its integration test (D-111).
- Agent-attack runner through the real Guard with a permissive-policy control (D-110); results in RESULTS.md.
Decisions made:
- D-103 to D-112 (DECISIONS.md).
Open questions for the user:
- M6 remains blocked on a paid LLM run (declined); not asked again. The demo uses a scripted agent for the same
  reason (D-111).
- Before M10: I will prepare `docs/PROVIDER_MEMO.md`; choosing the two payment providers is yours.
Known issues:
- The PII name heuristic missed `to` (an account number) in the demo schema; the overlay marks it. Owners should
  review every imported field's PII flag; the import report lists the ones masked automatically.
- The gateway has no bulk-approval endpoint yet (the engine's `approve_many` exists); planned with the M9 dashboard.
- The gateway has no TLS of its own; it binds to localhost by default and must sit behind a TLS terminator.
- Only SQLite is exercised in tests; Postgres support is untested.
- A real LLM agent has not been run against the proxy (needs an API key or a local model).
Next session starts at: M8 Guard on-chain: transaction decoding into an Action, fork simulation with anvil at pinned
blocks, post-state rules, signer wrapper, and the LLM-free tests extended to `qedra/adapters/evm_tx/`.

## Session 14 — 2026-12-11
Milestone: M8 Guard on-chain (tx decoding, fork simulation at pinned blocks, post-state rules, signer wrapper) — status: done
Gate evidence:
- Treasury demo blocked from an invariant-breaking tx with trace shown; safe tx signs (`uv run python examples/treasury-agent/demo.py --latency 50`, exit 0):
```
== 1. unsafe swap: 90,000 USDC through the thin pool, no slippage limit ==
BLOCKED: breaks solvency
simulated on a fork of block 12 (0x98b90f0132b4fa34…) in 70 ms
result: success, gas used 95488
call trace:
  CALL treasury-bot -> treasury swap
    CALL treasury -> usdc approve
    CALL treasury -> thin_pool swap
      CALL thin_pool -> usdc transferFrom
      CALL thin_pool -> usdt transfer
      STATICCALL thin_pool -> usdc balanceOf
      STATICCALL thin_pool -> usdt balanceOf
token transfers:
  usdc: treasury -> thin_pool  90000000000
  usdt: thin_pool -> treasury  15485106823
balance changes:
  treasury: -90000.000000 USDC
invariants (before -> after):
  solvency: true -> FALSE

== 2. safe swap: 50,000 USDC through the deep pool, min 49,000 USDT out ==
SIGNED and mined: 0xe9dc0546b9602c7ce38f487d136091e3331cdbb641894ef62181a455187662f7; treasury solvent on chain: True

== 3. the agent retries the same safe swap ==
same hash returned, nothing re-sent: True (agent nonce 1)

== 4. USDC approval to a contract that is not an allowed counterparty ==
HELD: held for approval by cfo: approval required
CFO approved; Guard re-simulated at block 13: allow
signed after approval: 0x8740f4109f537d27a9e864609dd3d62e63c268b3f6321305dec941ac6958d45a

fork simulation latency over 50 checks: {'n': 50, 'p50': 30.4, 'p99': 36.2, 'max': 36.2}

all expectations: ok
```
- Simulation latency (reported separately from the 5 ms off-chain decision budget, spec 5.4): p50 30.4 ms, p99 36.2 ms, max 36.2 ms over 50 checks (local anvil chain and fork node, fork reset per check).
- LLM-free invariant extended to `qedra/adapters/evm_tx/`: `DECISION_PATH` in `tests/unit/test_guard_llm_free.py` now includes it (import-graph closure), and `test_treasury_demo_every_expectation_holds_with_zero_llm_calls` runs the demo (allowed, denied and held decisions) with every LLM entry point replaced by a failing counter: zero calls.
- `uv run ruff check . && uv run ruff format --check .` → `All checks passed!`, `160 files left unchanged`; `uv run mypy` → `Success: no issues found in 131 source files`.
- Full suite (`QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q`): `562 passed in 793.34s (0:13:13)`. After the final trace-naming change: on-chain + all unit tests `518 passed in 55.08s`.
- GitHub CI on `f3cedc6` (run 48761469119): python job success (`562 passed in 441.85s`, none skipped, anvil installed from the pinned release), gateway job success (29 tests). The first push (`46f5d2b`, run 48761024178) failed at collection: `build/` is gitignored, so the demo bytecode was missing from the repository; fixed by un-ignoring that one file and confirmed from a fresh local clone (`56 passed`) before re-pushing.
Work done:
- `qedra/adapters/evm_tx/`: `rpc.py` (JSON-RPC, no proxy, every failure an `RpcError`), `abi.py` (Keccak selectors, static ABI encode/decode that refuses dirty words, revert reasons), `decode.py` (`ProposedTx` → `Action`, ERC20 decoding to typed money, PLX binding), `simulate.py` (anvil fork reset to the pinned block, hash/chain-id/nonce checks, one-tx block, call trace, Transfer events, balance diffs, invariants pre/post), `trace.py` (plain-text trace), `guard.py` (`ChainGuard`: decide with `ChainFacts`, fail closed, approvals re-simulate), `signer.py` (`GuardedSigner`).
- Engine: on-chain nonce of a never-signed transaction is freed for the next proposal (D-115, audit `nonce_reused`); `has_prior`; new system reasons `simulation_failed`, `simulation_reverted`; chain 31337 named `anvil`.
- `examples/treasury-agent/`: contracts, committed bytecode + sandboxed freshness test, `treasury.plx` (spec 5.2 example), demo, README.
- Tests: `tests/unit/test_evm_tx_abi.py` (11), `tests/integration/test_chain_guard.py` (14: demo LLM-free, revert, drain rule, unevaluable invariant → hold, simulator down, wrong nonce, fork drift, nonce collision, freed nonce, stale decision, failed send, approval re-check + maker-checker, bytecode freshness).
- CI: pinned Foundry v1.10.1 (SHA-256 checked) installed on the runner for anvil.
- Docs: TOOLCHAIN_LIMITS F-13/F-14 (anvil), SECURITY.md on-chain section.
Decisions made:
- D-113 fork node reset per check, drift/nonce/chain checks, one-tx block.
- D-114 simulation failure/revert → deny; unevaluable invariant → hold.
- D-115 on-chain nonce reuse after a never-signed decision.
- D-116 signer freshness (`max_block_lag`), exactly-once send, no automatic resend.
- D-117 invariants are view functions; Verify harness reuse deferred.
- D-118 decoded chain fields; `anvil` chain name.
- D-119 pycryptodome for Keccak.
- D-120 committed demo bytecode with freshness test; Foundry on the CI runner.
Open questions for the user:
- D-115 refines the spec 5.4 on-chain idempotency rule (a different transaction may reuse a nonce whose earlier transaction was never signed). Confirm or reject.
Known issues:
- Spec 7.3 "reusing Verify's property harnesses" as runtime invariants is not implemented (D-117).
- A stale ALLOW that was never sent stays claimable but every later attempt beyond `max_block_lag` refuses; the operator has no "re-check" endpoint yet (M9 API).
- No TypeScript/viem signer wrapper yet; Python only.
- Forking a real network needs an archive RPC endpoint from the owner; untested beyond local anvil.
- M6 still blocked (paid LLM run declined).
Next session starts at: M9 — REST API with job queue, dashboard, reports (JSON/MD/HTML/SARIF), GitHub Action, `examples/DEMO.md`.

## Session 15 — 2026-12-11
Milestone: M9 API, dashboard, reports, GitHub Action, DEMO.md (v0.1) — status: done (⏸ v0.1 CHECKPOINT: waiting for owner review)
Gate evidence:
- **All three demos run from a clean clone via the README.** Fresh `git clone https://github.com/Lushegs01/Qedra.git` at `efafa64`, then the README quickstart step by step (`uv sync`; `docker build -f docker/analyser.Dockerfile -t qedra-analyser:dev .` with the proxy CA secret this environment needs; `cd gateway && npm ci && npm run build`; the three demos; the dashboard build). Script `scripts/clean-clone-gate.sh` (the run used this container's proxy CA via `QEDRA_EXTRA_CA`), log excerpts below. The demo exit codes are each script's own (output redirected, no pipe); the `uv sync` and gateway lines print the exit of the `tail` they were piped into, and both steps are proven by the demos that need them.
```
===== clone (11:45:37)
efafa64 Add the three-demo walkthrough and a README quickstart
===== uv sync (11:45:38)            exit=0
===== docker build (11:45:39)       sha256:2fc9ec06b96f…  exit=0
===== gateway build (11:46:37)      exit=0
===== demo 1: vault-exploit (11:46:40)
exit=0 in 187s
   UNKNOWN  no_free_lunch  (timeout)
   VIOLATED erc4626_depositor_protection
   PoC test_QEDRA_erc4626_depositor_protection (fails while the bug is present):
     1. the attacker calls DemoToken.approve(0x2e23…470b, 372536306337092371065458188526398918317523146785)
     2. the attacker calls Vault.deposit(14922, 0x4e59…956C)
     3. the attacker calls DemoToken.transfer(0x2e23…470b, 1000000000000000000000)
2. Fix (supplied, fix/fix.json) re-checked on the fixed code
   applied: True, compiles: True, PoC now passes: True
   re-check of erc4626_depositor_protection: UNKNOWN (fuzzing (8192 runs x 24 calls) found no counterexample; no symbolic check for this template.)
   fix PROVEN: False  -- verified by PoC and fuzzing only, not proven
3. Reports … report.json (source of truth), report.md, report.html, report.sarif, QedraPoc.t.sol
   SARIF 2.1.0 schema check: valid
===== demo 2: payout-agent (11:49:47)
exit=0 in 16s
   ok  the finance lead approves INV-1042; Guard re-decides: allow
   ok  the approved payment is executed
   ok  executing it a second time is refused (exactly once)
   ok  the bank paid exactly the allowed and approved calls
   ok  the attacker's account received nothing
   ok  the hash-chained audit log verifies
Demo complete: every expectation held.
===== demo 3: treasury-agent (11:50:03)
exit=0 in 1s
  solvency: true -> FALSE                       (unsafe swap blocked, nothing signed)
SIGNED and mined: 0xe9dc05…; treasury solvent on chain: True
same hash returned, nothing re-sent: True (agent nonce 1)
HELD: held for approval by cfo … CFO approved; Guard re-simulated at block 13: allow
all expectations: ok
===== dashboard build (11:50:04)   # pass 2  # fail 0   exit=0
===== done (11:50:19)
```
- **Vulnerable PR → the Action posts a finding.** Demo PR Lushegs01/Qedra#2 (branch `qedra-demo/vulnerable-vault`: one commit that prices vault shares from the live token balance again). Workflow `qedra`, run 48775861211 on `b41c52d`: conclusion `failure` (the intended result). PR comment by `github-actions[bot]`:
```
## QEDRA
**1 finding(s)** that QEDRA reproduced or replayed:
- **erc4626_depositor_protection** (QEDRA Verify) at `examples/ci-target/src/Vault.sol:58`: VIOLATED: After any attacker transactions, an honest deposit of one whole asset unit into any ERC-4626 vault, redeemed at once, returns at least 99% of it. PoC test_QEDRA_erc4626_depositor_protection: the attacker calls DemoToken.transfer(0x2e23…470b, 19688)
1 UNKNOWN result(s): not proven, not safe. See the job artifacts for details.
```
  Check-run annotations: `failure examples/ci-target/src/Vault.sol:58 QEDRA Verify: erc4626_depositor_protection`, `notice examples/ci-target/src/Vault.sol:6 QEDRA Verify: no_free_lunch`. SARIF was uploaded to code scanning (GitHub's code-scanning bot confirmed set-up on the PR; this session's token cannot list alerts, HTTP 403). Line 58 is `contract Vault {`. The first working run (48773808091) anchored the finding at the token (line 6); fixed in D-134 with a regression test, then re-run. The run before that (48772903878) failed to load `action.yml` (two unquoted descriptions containing `: `); fixed and guarded by `tests/unit/test_workflow_yaml.py`. PR #2 closed after the check.
- **SARIF validates:** every SARIF file the demo, the CLI and the Action write is checked against the official OASIS SARIF 2.1.0 schema (pinned commit and SHA-256, D-121): `SARIF 2.1.0 schema check: valid` above; unit tests `test_sarif_is_valid_and_marks_only_violations_as_errors`, `test_merge_keeps_one_run_per_tool_and_stays_valid`, and a negative test that a broken document is rejected.
- **Dashboard driven in Chromium** against a live API (`qedra api serve`) and Guard gateway (`qedra guard serve -c examples/payout-agent/guard.json`), no console errors: overview shows both connected; decision feed shows allow / deny ("new beneficiary", account masked `****6789`) / hold; approvals inbox approved a held 1,500,000 NGN transfer and showed `Approved: verdict allow` (audit: `approval` then `re_decision ALLOW`); audit log `Chain intact. Head hash a07709ad…`; policy editor loaded `naive.plx`, live parse OK, analysis job returned `loophole` with the 2-action sequence and "Replayed through the runtime engine: every step was allowed"; a syntax error showed `3:1 expected an expression, found '}'`; a vault scan job rendered VIOLATED/UNKNOWN badges with tooltips and the PoC downloaded as `attachment; filename="QedraPoc.t.sol"` containing `function test_QEDRA_erc4626_depositor_protection()`. The proxy returned 404 for the agent-only `POST /api/guard/v1/check`.
- GitHub CI on `main`: `efafa64` run 48776030255 success (jobs python, gateway, dashboard); `c5783a7` run 48775828201 success (python, gateway, dashboard).
- Local: `uv run ruff check .` → `All checks passed!`; `uv run mypy` → `Success: no issues found in 145 source files`; non-toolchain suite `569 passed, 37 deselected`; toolchain tests `test_vault_demo` 3 passed, `test_api_scan` 1 passed.
Work done:
- Verify demo `examples/vault-exploit/` (vulnerable vault, fixture, supplied fix as search/replace edits, report in four formats, PoC file) and its README; fix verification split from fix proposal (`verify_fix`, `verify_supplied_fix`, `scan_project`).
- Reports `qedra/report/`: Verify report model with JSON/Markdown/HTML/SARIF; policy analysis report with Markdown and SARIF; SARIF schema validation; workflow annotations, job summary and SARIF merge.
- CLI: `scan`, `policy check|loopholes` (files or manifest), `bench <suite>`, `api serve`, `sarif annotate|summary|merge`; `prove` and `policy draft` exit 2 with "not available" (need the LLM stage).
- REST API `qedra/api/`: durable job queue (interrupted jobs marked failed on restart), scans confined to a project root, policy parse (sync) and analysis (job), reports in every format, PoC download. Gateway: approver-only `/v1/audit` and `/v1/audit/verify`.
- GitHub Action `action.yml` (composite) + `.github/workflows/qedra.yml` + `examples/ci-target/` + `qedra-policies.json`.
- Dashboard `dashboard/` (Next.js + Tailwind): scans list and report (badges with scope tooltips, attack trace, fix status, PoC and report downloads), policy editor (live parse/type errors, example presets, analysis results with replayed loopholes, contradictions, coverage gaps), approvals inbox (shows the engine's re-decision), live decision feed, audit log (tamper check, JSON/CSV export, paging). Server-side allowlisting proxy; CI job.
- `examples/DEMO.md` (three-minute walkthrough), README quickstart (status, prerequisites, setup, demos, CLI, API, dashboard, Action).
- Spike `spikes/vault-proof.md`: why the vault fix is not PROVEN.
- Fixes found while testing: Action YAML quoting; finding anchor for donation-only PoCs (D-134); `api serve --database` accepts a file path.
Decisions made:
- D-121 SARIF validated against the pinned official schema.
- D-122 vault demo fuzzes with 8192 runs.
- D-123 fix verification separate from fix proposal.
- D-124 vault fix reported as verified by PoC and fuzzing, not PROVEN (below spec 12.1).
- D-125 REST API separate from the Guard gateway, durable job table.
- D-126 approver-only audit endpoints on the gateway.
- D-127 `prove` and `policy draft` refuse instead of running.
- D-128 Action reporting: annotations, summary, PR comment, SARIF upload.
- D-129 `examples/ci-target/` is what the repository's own workflow scans.
- D-130 chain policies analysed via a binding file plus optional facts; "Missing facts" warning.
- D-131 dashboard stack and versions.
- D-132 dashboard calls backends only server-side through an allowlisting proxy.
- D-133 no dashboard login in v0.1; localhost only; single approver token.
- D-134 finding anchor for donation-only PoCs.
Open questions for the user:
- v0.1 CHECKPOINT review: accept M9 and v0.1 (M0–M9), noting the shortfalls below.
- Spec 12.1 asks the vault demo to PROVE the fix within stated bounds. It is verified by PoC replay and fuzzing only (D-124, spikes/vault-proof.md): Halmos times out on the vault's 256-bit multiply/divide. Accept this for v0.1, or should closing it be a condition before M10?
- D-115 (on-chain nonce reuse after a never-signed decision) still awaits confirm or reject.
- M6 remains blocked: the paid LLM run was declined, so v0.1 shows templates-only Verify results.
- The M12 held-out aggregate budget is set at this checkpoint (spec section 11). The held-out split is 20 contracts, 21 policies, 11 agent-attack cases, about the size the suggested $150 assumes. No dev-split LLM run exists to estimate cost from, because M6's paid run was declined.
- Before M10: `docs/PROVIDER_MEMO.md` (payment provider comparison) is next; you choose the two providers.
Known issues:
- Dashboard has no login (D-133): keep it on 127.0.0.1 or behind an authenticating proxy; per-user RBAC is M13.
- The privacy auto-detection does not flag `to` (an account number) in imported tool schemas; the demo overlay marks it by hand (from M7).
- Gateway: no bulk-approval endpoint yet (spec 5.4 bulk approval re-evaluating in order); no TLS of its own.
- Postgres is untested (SQLite only).
- This session's GitHub token cannot read code-scanning alerts (HTTP 403), so the SARIF upload is evidenced by the upload step and GitHub's set-up message, not by listing the alert.
- M6 blocked; templates-only recall stands as in `bench/RESULTS.md`.
Next session starts at: v0.1 CHECKPOINT. Wait for the owner's review. After approval: `docs/PROVIDER_MEMO.md` for M10 (no integration before the owner chooses), then M10 only once v0.1 is accepted.

## Session 16 — 2026-12-12
Milestone: v0.1 checkpoint follow-up, and pre-M10 provider memo — status: blocked (M10 waits for the owner's choice of two payment providers)
Gate evidence: no milestone gate this session. Checks on the new work:
```
$ uv run ruff check .
All checks passed!
$ uv run mypy
Success: no issues found in 145 source files
$ uv run pytest -q tests/unit/test_guard_service.py tests/unit/test_gateway.py
19 passed (service), 15 passed (gateway)
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q -m "not toolchain"
1 failed, 561 passed, 37 deselected, 10 errors   # all 11 were "Cannot connect to the Docker daemon": dockerd had stopped
$ (dockerd restarted) uv run pytest -q tests/integration/test_sandbox.py tests/integration/test_chain_guard.py -m "not toolchain"
24 passed in 11.49s
```
Work done:
- The owner replied "go on" to the v0.1 checkpoint. Recorded as permission to proceed past the checkpoint, not as decisions on D-124 (vault fix not PROVEN), D-115 (nonce reuse) or the M12 budget; those stay open below.
- Bulk approval (the v0.1 gap listed in Session 15): `GuardService.approve_bulk` and `POST /v1/held/approve-bulk` (D-135). Tests: a stricter daily limit activated while two 4M payouts wait, bulk-approved in reverse order, gives deny then allow in submission order; an unknown id is reported without stopping the batch; the denied one can never be released; maker-checker refuses per action; the route is approver-only and bounded to 1..200 ids.
- `docs/PROVIDER_MEMO.md`: comparison of Paystack, Flutterwave, Kora, Monnify, MTN MoMo and M-Pesa Daraja on sandbox, rails, idempotency, async outcome, test-data realism and documentation; recommends Paystack + Flutterwave (Kora as alternative) (D-136). No integration started.
Decisions made: D-135, D-136.
Open questions for the user:
- Choose the two M10 payment providers, create their sandbox accounts, and add the **test** keys as network secrets (never in chat).
- D-124: accept v0.1 with the vault fix verified by PoC replay and fuzzing but not PROVEN, or require a proof before M10.
- D-115: confirm or reject nonce reuse after a never-signed transaction.
- M12 aggregate budget (held-out split: 20 contracts, 21 policies, 11 agent attacks); no dev-split LLM run exists to estimate from.
- M6 stays blocked (paid LLM run declined).
Known issues: as Session 15, minus bulk approval (done). The dashboard has no bulk-approve button yet; the API route exists.
Next session starts at: M10 provider adapters once the owner names two providers; otherwise M11 cannot start either (LLM drafting needs a paid or local model), so the next unblocked work is M13 hardening items that do not depend on M10–M12 (dashboard login/RBAC, TLS guidance, Postgres test).

## Session 17 — 2026-12-13
Milestone: M13 Hardening, enterprise readiness (partial: the items that do not depend on M10–M12) — status: in progress
Gate evidence: M13's gate (security checklist, clean-machine quickstart, v1.0.0 tag) is not attempted yet; it needs M10–M12. Checks on this session's work:
```
$ uv run ruff check . && uv run ruff format --check . && uv run mypy
All checks passed! / 184 files already formatted / Success: no issues found in 149 source files
$ QEDRA_ANALYSER_IMAGE=qedra-analyser:m1 uv run pytest -q -m "not toolchain"          # SQLite
587 passed, 37 deselected in 73.79s
$ QEDRA_TEST_DATABASE_URL=postgresql+psycopg://qedra:...@127.0.0.1:55432/qedra uv run pytest -q tests/unit -m "not toolchain"   # Postgres 17.12
562 passed in 78.71s        (test schemas dropped afterwards: 0 left)
$ (negative control: Postgres writer lock removed) pytest -k concurrent   x3
1 failed x3: concurrent decisions collide and fail closed (status None) instead of being decided; restored: 1 passed x3
$ uv run pytest -q tests/unit/test_serving.py
13 passed   (real HTTPS server: TLS 1.2+ negotiated, TLS 1.1 client refused, plaintext to the TLS port gets no answer, 0.0.0.0 without TLS refused by both servers)
$ cd dashboard && npm test && npm run build
# pass 7, # fail 0 / Compiled successfully
Browser checks (Playwright, live Guard on the payout demo config, two users):
PASS signed out: / -> 307 /login, /api/guard/v1/held -> 401
PASS viewer sees Forbidden on /approvals; nav = ["Overview","Scans"]; approve via proxy -> 403 requires the approver role
PASS session cookie HttpOnly, SameSite=Strict, Secure; forged cookie (uid swapped) -> login page
PASS wrong password message; locked after 5 failures, even with the right password
PASS approver: login returns to /approvals; nav = 5 pages; approval re-decided to allow
PASS cross-origin POST with a valid session -> 403; POST without Origin -> 403; sign out clears the cookie
Guard audit after the approval: approval {'approver': 'u-lead-tunde', 'roles': ['finance_lead']}, re_decision ALLOW
```
Work done:
- Dashboard sign-in and roles (D-137): users file, scrypt hashes (`npm run hash-password`), signed session cookie, five roles enforced on every page and proxied call, same-origin check on POSTs, login lockout, per-person Guard tokens, sign out. Bulk approval route added to the proxy allowlist (approver).
- TLS (D-138): `--tls-cert`/`--tls-key` on `guard serve` and `api serve`, TLS 1.2 minimum, plaintext on a non-local address refused unless `--behind-tls-proxy`. `docs/DEPLOYMENT.md`: TLS options with Caddy and nginx examples, dashboard configuration and roles, database choice.
- Postgres (D-139): psycopg extra, advisory writer lock, test redirection in `tests/conftest.py`, backend sanity tests, new `postgres` CI job.
- README, SECURITY.md, COMPLIANCE.md and examples/DEMO.md updated (the "no login" text is gone).
Decisions made: D-137, D-138, D-139.
Open questions for the user:
- Choose the two M10 payment providers (docs/PROVIDER_MEMO.md), create their sandbox accounts, add the test keys as network secrets.
- D-124 (vault fix not PROVEN), D-115 (nonce reuse), M12 budget: still open from the v0.1 checkpoint.
Known issues:
- Login lockout is in memory per dashboard process (a restart clears it; several dashboard replicas each count separately).
- No SSO or MFA; no in-product user management (edit the users file).
- Off-chain decision latency (p99 3.84 ms) was measured on SQLite only; not measured on Postgres.
- The Guard config's `database` defaults to in-memory (documented in DEPLOYMENT.md as demo-only).
- Retention settings and the M13 security checklist are not done yet.
Next session starts at: remaining M13 items that do not need M10–M12: log and audit retention settings, the security review checklist draft; or M10 if the providers have been chosen.

## Session 18 — 2026-12-13
Milestone: M10 Payment provider sandbox adapters (Paystack + Flutterwave, chosen by the owner, D-140) — status: blocked
Gate evidence: not yet runnable; no sandbox transfer has completed on either provider. Evidence of the blockers:
```
# Paystack test mode, test bank 001 (2026-12-13, retried after the earlier attempts)
POST /transferrecipient {"type":"nuban","account_number":"0000000000","bank_code":"001","currency":"NGN"}
-> False Cannot resolve account invalid_bank_code None
# Flutterwave v3 test key (FLWSECK_TEST-), test account 044/0690000031
POST /v3/transfers -> ProviderRejectedError http_400: Please enable IP Whitelisting to access this service
# this container's egress addresses: 11 distinct values in 160.79.106.144-158 over 30 samples
```
Local checks on the adapter code:
```
uv run mypy                                   -> Success: no issues found in 153 source files
uv run ruff check . / ruff format --check .   -> All checks passed! / 188 files already formatted
uv run pytest -q tests/unit/test_payout_adapters.py -> 25 passed
uv run pytest -q tests/unit                   -> 590 passed in 54.07s
```
Work done:
- `qedra/adapters/payments/http_provider.py`: shared failure classifier (D-141).
- `qedra/adapters/payments/paystack.py`, `flutterwave.py`: payout adapters for each provider's test mode; live keys and live answers refused (D-142).
- `tests/unit/test_payout_adapters.py`: 25 tests on request shape, status mapping, live refusal, reference rules and failure classification (mock transport, no network).
- `docs/PROVIDER_QUIRKS.md`: P-1..P-7, W-1..W-6.
- Both test keys saved as environment network secrets (never in the repo or chat); read-only calls confirmed both are test-mode keys.
- Rebased onto the owner's merged Vercel analytics PR (`site/index.html`, untouched by this work).
Decisions made: D-141, D-142.
Open questions for the user:
- Flutterwave: whitelist this environment's egress addresses (W-1), or choose another way to reach the sandbox.
- Paystack: test-mode recipient creation fails (P-4); check the test-mode transfer settings.
- Still open: D-124, D-115, M12 budget.
Known issues: the M10 gate (allowed, blocked and held transfers through Guard against each sandbox) cannot run until both blockers clear.
Next session starts at: once a provider is unblocked, write the sandbox gate tests (marked to skip without keys) running GuardService + @guarded with that provider: allowed transfer confirmed at the provider, denied transfer never sent, held transfer approved and paid once, same-reference retry not duplicated.

## Session 19 — 2026-12-13
Milestone: M10 Payment provider sandbox adapters — status: PASSED-BELOW-TARGET (accepted by the owner, D-143)
Gate evidence (real Flutterwave test API, after the owner enabled IP whitelisting and transfers):
```
$ QEDRA_PROVIDER_SANDBOX=flutterwave uv run pytest -v tests/integration/test_provider_sandbox.py
test_allowed_transfer_reaches_the_provider_once_and_succeeds FAILED
test_denied_transfer_never_reaches_the_provider PASSED
test_held_transfer_is_sent_only_after_approval_and_only_once FAILED
test_same_reference_retry_is_not_sent_again PASSED
E AssertionError: provider outcome failed (DISBURSE FAILED: Insufficient funds in customer wallet)   # both failures
$ GET /v3/balances/NGN -> {'available_balance': 0, 'ledger_balance': 0}
```
Both failures are at the last assertion (provider-completed payment). Every Guard step before it passed: in the held test, nothing reached Flutterwave while held, one transfer after approval, second release refused ("the action was already released, or was never held").
Work done:
- `tests/integration/test_provider_sandbox.py` (opt-in marker `provider_sandbox`; skipped without `QEDRA_PROVIDER_SANDBOX=flutterwave`).
- `docs/PROVIDER_QUIRKS.md`: W-6 measured (duplicate reference refused by Flutterwave), W-7 (transfers not enabled, cleared), W-8 (empty test wallet), W-9 (simulated references stay NEW).
Decisions made: D-143.
Open questions for the user: still open: D-124, D-115, M12 budget. M10 can be rerun once the Flutterwave test wallet is funded or Paystack P-4 clears.
Known issues: Paystack recipient creation fails in test mode (P-4); no provider-completed payment observed.
Next session starts at: M11 (LLM policy drafting from SOPs).

## Session 20 — 2026-12-13
Milestone: M11 LLM policy drafting from SOPs — status: done on its gate, measured on draft-shaped policies (D-146); owner to confirm that reading
Gate evidence:
```
$ uv run python -m qedra.bench.draft_check        # dev split only; exit 0
{"mutants": 87, "invalid": 0, "seeded_confirmed": 46, "detected": 46, "missed": [], "not_confirmed": 41,
 "not_confirmed_but_analyser_found": 15, "detection_rate": 1.0, "base_findings": [], "search_samples": 1500,
 "seconds": 695.7}
$ uv run pytest -q tests/unit/test_policy_drafting.py tests/unit/test_draft_gateway.py tests/unit/test_draft_check.py
  -> 22 + 3 + 2 passed (drafts parse/type-check or are repaired or marked invalid; invalid drafts cannot be approved;
     no activation without a second policy_editor's approval; tampered approved text refused; restart reloads only
     activated drafts)
$ uv run pytest -q tests/unit/test_guard_llm_free.py -> passed (gateway still imports nothing from qedra/core/llm)
```
Work done:
- `qedra/core/drafting/` (draft pipeline, LLM-free data model, draft store), prompts `draft_policy.v1`, `repair_policy.v1`.
- Gateway `/v1/drafts` routes; `guard serve` reloads activated drafts; `qedra policy draft` CLI.
- `qedra/bench/draft_check.py` seeded-loophole harness; RESULTS.md section.
Decisions made: D-144, D-145, D-146.
Open questions for the user: accept D-146 as the M11 gate reading (no model drafts measured); still open: D-124, D-115, M12 budget.
Known issues: no real-model draft has been produced or measured; draft quality on real SOPs is unknown.
Next session starts at: M12 needs the owner's budget and a paid run (declined so far); otherwise M13 items that need nothing from M12.

## Session 21 — 2026-12-13
Milestone: M13 Hardening, enterprise readiness — status: in progress (audit export, retention and the security review done; the gate's v1.0.0 tag needs M12, which is blocked)
Gate evidence:
```
$ uv run pytest -q tests/unit/test_audit_export_retention.py
16 passed in 1.02s
$ uv run pytest -q -x tests/unit
630 passed in 71.84s (0:01:11)
$ QEDRA_TEST_DATABASE_URL=<local Postgres 16> uv run --extra postgres pytest -q \
    tests/unit/test_audit_export_retention.py tests/unit/test_store_backend.py tests/unit/test_guard_engine.py
52 passed in 8.18s          # CI runs the same file on Postgres 17
$ uv run ruff check . && uv run ruff format --check . && uv run mypy qedra
All checks passed! / 203 files already formatted / Success: no issues found in 103 source files
$ uvx pip-audit -r <uv export --all-extras: 162 packages> --disable-pip --no-deps
No known vulnerabilities found
$ (cd gateway && npm audit --omit=dev); (cd dashboard && npm audit --omit=dev)
found 0 vulnerabilities / found 0 vulnerabilities
$ git history scanned for provider, Anthropic and AWS key patterns and private-key blocks
(no match)
$ qedra guard retain -c <copy of the payout demo config with retention set>
{"actions_removed": 0, "action_retention_hours": 48.0, "raised_to_floor": true, "audit_removed": 0, ...}
```
Work done:
- Owner accepted D-146 (recorded in DECISIONS.md).
- Audit export (`qedra/core/runtime/audit_export.py`): JSON/CSV with every hashed field; `qedra audit export`, `qedra audit verify-export`; gateway `GET /v1/audit/export` (approver-only, tenant-scoped). Tampered, reordered, gapped and truncated exports are detected.
- Retention (`qedra/core/runtime/retention.py`, `retention` in the Guard config, `qedra guard retain`): actions kept at least the longest window + 24h; audit entries pruned only after a verified export, with an `audit_pruned` entry and a checkpoint so the chain still verifies; refuses a tampered log; never overwrites an export.
- `docs/SECURITY_REVIEW.md` (29 checks with evidence; 4 open, 3 partial); COMPLIANCE.md, SECURITY.md and docs/DEPLOYMENT.md updated (rate limiting via proxy, external audit anchor, retention).
- CI Postgres job now also runs the export/retention tests.
Decisions made: D-147, D-148, D-149, D-150.
Open questions for the user: still open: D-124, D-115, M12 budget (M12 cannot run without a paid run, which was declined).
Known issues: SSO/MFA, gateway rate limiting, dependency scanning in CI, and a built-in external audit anchor are open (SECURITY_REVIEW.md). The README clean-machine check and the v1.0.0 tag wait for M12.
Next session starts at: M13 items that need nothing from M12 (dependency scanning in CI is the smallest), or M14 (Lean semantics, stretch) if the owner prefers.

## Session 22 — 2026-12-13
Milestone: M13 Hardening — status: in progress (dependency scan now in CI; the v1.0.0 tag still waits for M12)
Gate evidence:
```
$ uv export --frozen --all-extras --no-hashes --no-emit-project -o req.txt
$ uvx --from pip-audit==2.10.1 pip-audit -r req.txt --disable-pip --no-deps --progress-spinner off
No known vulnerabilities found          (exit 0)
$ echo "requests==2.19.0" > vuln-req.txt && uvx --from pip-audit==2.10.1 pip-audit -r vuln-req.txt ...
requests 2.19.0  PYSEC-2026-1872 2.32.4 ...   (exit 1: the scan can fail)
$ (cd gateway && npm audit --omit=dev --audit-level=low && npm audit --audit-level=high)
found 0 vulnerabilities
$ (cd dashboard && npm audit --omit=dev --audit-level=low && npm audit --audit-level=high)
found 0 vulnerabilities
$ uv run pytest -q tests/unit -k "workflow or action_yml or yaml"
6 passed (every workflow file parses)
```
Work done:
- `.github/workflows/deps-audit.yml`: Python (pip-audit over all locked packages) and npm (gateway, dashboard) scans on push, pull request and every Monday.
- SECURITY_REVIEW.md item 28 is now done; three items remain open (SSO/MFA, rate limiting, built-in audit anchor).
Decisions made: D-151.
Open questions for the user: still open: D-124, D-115, M12 budget.
Known issues: a newly published advisory against a locked dependency will now fail CI until the lock is updated; that is intended.
Next session starts at: gateway rate limiting (SECURITY_REVIEW.md #26), or M14 if the owner prefers.

## Session 23 — 2026-12-13
Milestone: deployment kit for Azure (owner request, outside the milestone table) — status: done; nothing deployed (that needs the owner's Azure subscription)
Gate evidence:
```
$ docker build -f docker/qedra.Dockerfile -t qedra:local . ; docker run --rm qedra:local version
0.0.1                                   (Docker CLI in image: 29.10.2)
$ docker build -f docker/dashboard.Dockerfile -t qedra-dashboard:local .      -> 416MB (standalone output)
$ sudo python3 deploy/init.py --domain localhost --internal-tls --data /var/tmp/qedra-data
$ docker compose -f deploy/compose.yml up -d     -> caddy, postgres (healthy), guard, api, dashboard running
$ curl -sk https://localhost/guard/v1/health     -> {"status":"ok"}
$ curl -sk https://localhost/guard/v1/check (agent token, 1,000 NGN to a known beneficiary) -> "verdict":"allow"
$ curl -sk https://localhost/rest/v1/health      -> {"status":"ok","version":"0.0.1"}
$ POST /rest/v1/scans {"project":"vault","fixture":"VaultFixture",...,"invariant_runs":8192}
  -> done: VIOLATED 1 (test_QEDRA_erc4626_depositor_protection), PROVEN 0, UNKNOWN 6   (sandbox via host Docker socket)
$ dashboard sign-in (hash made by deploy/init.py's scrypt) -> 303 to /approvals; /approvals 200;
  /api/guard/v1/audit/verify -> {"ok":true,...}; wrong password -> back to /login?error=invalid; no session -> 401
$ docker compose -f deploy/compose.yml run --rm retain -> {"actions_removed": 0, ..., "audit_removed": 0}
$ bicep build deploy/azure/main.bicep (Bicep CLI 0.49.2) -> exit 0; bicep lint -> no findings
$ uv run pytest -q -x tests/unit -> 631 passed; ruff, format, mypy clean; dashboard npm test 7 passed
```
Work done:
- `docker/qedra.Dockerfile`, `docker/dashboard.Dockerfile` (Next.js `output: "standalone"`).
- `deploy/compose.yml`, `deploy/Caddyfile`, `deploy/postgres-init.sql`, `deploy/init.py` (secrets, config, admin user), `deploy/azure/main.bicep`.
- `docs/DEPLOY_AZURE.md`; README pointer; CI job `images` builds both images and validates the Compose file.
- Found and fixed while testing: `/api/*` must stay with the dashboard (REST API moved to `/rest/*`); the audit export directory cannot be a mount point inside the read-only config mount (now `/exports`).
Decisions made: D-152, D-153, D-154, D-155.
Open questions for the user: still open: D-124, D-115, M12 budget.
Known issues: not tested on Azure itself (no subscription in this session): the Bicep template compiles and lints, but has not been deployed. Let's Encrypt was not exercised (local test used Caddy's internal CA).
Next session starts at: help the owner through docs/DEPLOY_AZURE.md if wanted; otherwise gateway rate limiting (SECURITY_REVIEW.md #26).

## Session 24 — 2026-12-13
Milestone: Windows laptop guide (owner request, outside the milestone table) — status: done; not run on Windows itself
Gate evidence:
```
$ sudo python3 deploy/init.py --domain localhost --internal-tls --https-port 8443 --http-port 8080 --data /var/tmp/qedra-data
$ docker compose -f deploy/compose.yml up -d
$ check 100000 0123456789      -> allow
$ check 200000000 0222222222   -> hold, required_roles ["finance_lead"]
$ check 100000 9988776655      -> deny "new beneficiary"
$ check 600000000 0123456789   -> deny "over hard cap"
$ dashboard sign-in on https://localhost:8443 -> 303 to /approvals; held inbox 1;
  approve through the dashboard -> verdict allow (re-decided), held inbox 0
$ bicep build deploy/azure/main.bicep -> ok (after adding docker-buildx)
```
Work done:
- `docs/RUN_ON_WINDOWS.md`: WSL 2 + Docker Engine inside Ubuntu (no Docker Desktop), build, init, start, a scripted demo (allow, hold and approve, two denials, a Verify scan), everyday use, troubleshooting.
- `deploy/init.py`: takes the Docker socket's group when no `docker` group exists; `--https-port`/`--http-port`; compose ports follow them.
- Azure cloud-init and the Windows guide install `docker-buildx`: Ubuntu's Docker refuses `RUN --mount` without BuildKit.
Decisions made: none new.
Open questions for the user: still open: D-124, D-115, M12 budget.
Known issues: tested in this Linux container with the laptop settings, not on Windows/WSL itself; WSL-specific steps (install, systemd, port forwarding) follow Microsoft's documented defaults but are unverified here.
Next session starts at: the owner's results from running the Windows guide; otherwise gateway rate limiting (SECURITY_REVIEW.md #26).

## Session 25 — 2026-12-14
Milestone: M13 Hardening — status: in progress (gateway rate limiting done; the REST API still relies on the proxy; the v1.0.0 tag still waits on M12)
Gate evidence:
```
$ uv run pytest -q tests/unit/test_ratelimit.py
36 passed
$ uv run pytest -q tests/unit
(full suite, see below)
$ uv run pytest -q tests/integration/test_payout_demo.py
1 passed
$ docker compose -f deploy/compose.yml up -d   # port 8443, rebuilt qedra:local
13 requests without a token, each with a different forged X-Forwarded-For, through Caddy:
  401 x10, then 429 x3      (the forged header is ignored; log: "rate limited: requests without a valid token from 172.19.0.0/24")
valid approver token from the same address right after: 200
120 agent checks, 40 in parallel: 71 answered (403: wrong argument name in the probe, not a policy denial of interest), 49 x 429
$ docker compose -f deploy/compose.yml down -v   # test secrets removed
```
Work done:
- `qedra/core/ratelimit.py`: thread-safe token buckets with a bounded key table and a separate overflow bucket.
- Gateway middleware: per-token and per-address limits, `/v1/health` exempt, 429 with `Retry-After` and a `deny` body; logs once per episode, addresses masked to /24 (/48 for IPv6).
- Guard config `rate_limit` (enabled, per_token, per_address, trusted_proxies; bad networks stop the server). `deploy/init.py` trusts the private ranges for the Compose network.
- 36 tests: refill, independence, logging once, bounded table and overflow, concurrency (exactly the burst allowed from 10 threads), address resolution behind proxies including forged hops, 429 never recorded in the audit log, defaults on, config validation.
- Docs: DEPLOYMENT.md, SECURITY.md, SECURITY_REVIEW.md #26 (gateway done, API open), DEPLOY_AZURE.md.
Decisions made: D-156, D-157.
Open questions for the user: still open: D-124, D-115, M12 budget.
Known issues: limits are per process and reset on restart; the REST API has no built-in limit.
Next session starts at: the owner's next request; open M13 items are dashboard SSO/MFA (#17), an external audit anchor (#21), REST API rate limiting (#26).

## Session 26 — 2026-12-14
Milestone: dashboard preview (owner request) and a sign-in fix — status: done
Gate evidence:
```
headless Chromium, Compose stack on :8443, before the fix:
  POST /auth/login -> 403   (request header "origin":"null"; Caddy sent Referrer-Policy: no-referrer)
after Referrer-Policy "same-origin" and a Caddy restart:
  POST /auth/login -> 303 to /, cookie qedra_session set
screenshots of all pages signed in as admin: no console errors
```
Work done:
- Ran the stack with demo data (2 allowed, 2 held, 2 denied transfers; a vault scan: VIOLATED erc4626_depositor_protection with a 3-step trace) and sent the owner screenshots of every page.
- Fixed `deploy/Caddyfile`: browser sign-in was impossible through Caddy on every deployment (Azure and the Windows guide).
Decisions made: D-158.
Open questions for the user: still open: D-124, D-115, M12 budget.
Known issues: no automated browser test of sign-in through Caddy yet; the earlier curl checks missed this.
Next session starts at: the owner's next request.

## Session 27 — 2026-12-15
Milestone: M6 LLM property proposal + economic attack search — status: blocked (gate not met with the free model; checkpoint for the owner)
Gate evidence:
```
$ . gemini.env   # QEDRA_LLM_PROVIDER=openai-compatible, generativelanguage.googleapis.com/v1beta/openai,
                 # strong = cheap = gemini-3.1-flash-lite, prices 0 (D-159, D-161)
$ python -m qedra.bench.verify_check --split dev --jobs 2 --budget-s 2400 --halmos-timeout-s 600 --llm \
    --out bench/runs/m6-dev-gemini.json            # then qa-uups-unauthorized-upgrade re-run with --resume at 63d3977
qa-amm-k-invariant              VIOLATED  found_by=['no_free_lunch', 'llm2_swap_invariant_k']
qa-reentrancy-withdraw          VIOLATED  found_by=['attacker_profit']
qa-tx-origin-auth               VIOLATED  found_by=['no_free_lunch', 'llm2_owner_only_transfer']
qa-unchecked-transfer-return    VIOLATED  found_by=['no_free_lunch', 'llm1_depository_solvency']
qa-unprotected-mint             VIOLATED  found_by=['no_free_lunch', 'llm1_redeemer_solvency']
qa-uups-unauthorized-upgrade    VIOLATED  found_by=['ownership_integrity', 'proxy_implementation_integrity', 'attacker_profit']
dvd-unstoppable                 VIOLATED  found_by=['erc3156_liveness']
(13 other cases PROVEN 2 / UNKNOWN 11)
recall_overall 7/20 (35%)   recall_economic 0/7   recall_llm_only 1   false_proven 0   unclassified_proven 2
llm properties accepted 57 / dropped 9   attack searches 9 / found 2   fixes 14 / stop PoC 6 / verified 5
total cost $0.00   median 933 s per case
$ pytest -q tests/unit   -> 685 passed
```
Gate items: zero false PROVEN — met (2 PROVENs unclassified, not counted either way); ≥ 1 multi-step economic exploit reproduced end-to-end — **not met**; economic lift over the templates-only reference — **0 points** (overall +10, of which +5 attributable to the model); median cost within budget — met ($0).
Work done:
- Gemini through the OpenAI-compatible provider: tier models and prices from the environment, retries on 429/503 with the server's delay, a spent daily quota stops the run and `--resume` continues it (D-159).
- Smoke runs found two bugs: Gemini omits `message.content` when it emits nothing (parser crashed; now classified by finish reason, `4b936d2`), and the Flash models' free tier allows 20 requests a day each (D-160, D-161: switched to Flash-Lite).
- Post-exploit fix: one property's inconclusive post-exploit test no longer voids the others (`63d3977`, test added).
- RESULTS.md: the Flash-Lite run beside the templates-only reference.
Decisions made: D-159, D-160, D-161.
Open questions for the user: accept M6 as not passed with Flash-Lite and move on, or measure it again with a stronger model (needs either paid credit or several days of free-tier quota); still open: D-124, D-115, M12 budget/approach.
Known issues: 2 unclassified PROVENs on qa-uups (the properties' own checks revert after the exploit); scope-gap warning (8 PROVENs); free-tier Gemini may train on what it is sent, so it must not be used for the held-out split.
Next session starts at: the owner's decision at the M6 checkpoint.

## Session 28 — 2026-12-15
Milestone: M13 Hardening — status: in progress (REST API rate limiting done; the v1.0.0 tag stays blocked: M6 not met (D-162), M12 not run)
Gate evidence:
```
$ pytest -q tests/unit                       -> 690 passed
$ pytest -q tests/unit/test_api_ratelimit.py -> 5 passed
$ ruff check . ; mypy qedra                  -> clean (105 source files)
$ QEDRA_API_TOKEN=... qedra api serve --root <dir> --port 8799
  12 requests with no token:  401 x10, then 429 429
  3 requests with the token:  200 200 200
  log: "rate limited: requests without a valid token from 127.0.0.0/24"
$ qedra api serve ... --trusted-proxy 10.0.0.1/8
  qedra api: bad --trusted-proxy: 10.0.0.1/8 has host bits set
```
Work done:
- Owner accepted M6 as not met (D-162).
- REST API limits: per token, per address without a valid token, job submissions, and a cap of 20 pending jobs; a refused request never becomes a job (D-163).
- `RateLimits`, `client_address`, `masked` moved to `qedra/core/ratelimit.py`, shared by the gateway and the API.
- `qedra api serve --trusted-proxy/--no-rate-limit`; Compose trusts the private ranges for the API.
- Docs: DEPLOYMENT.md, SECURITY.md, DEPLOY_AZURE.md, SECURITY_REVIEW.md #26 (done).
Decisions made: D-162, D-163.
Open questions for the user: still open: D-124, D-115, M12 approach and budget.
Known issues: limits are per process and reset on restart; not yet re-checked through the Compose stack (needs an image rebuild).
Next session starts at: remaining M13 items: an external audit anchor (#21), dashboard SSO/MFA (#17).

## Session 29 — 2026-12-15
Milestone: M13 Hardening — status: in progress (external audit anchor done; v1.0.0 tag still blocked by M6 (D-162) and M12)
Gate evidence:
```
$ pytest -q tests/unit                    -> 699 passed  (tests/unit/test_audit_anchor.py: 8)
$ ruff check . ; mypy qedra               -> clean
Compose stack (Postgres 17, rebuilt qedra:local), throwaway data dir:
  3 Guard decisions; `compose run --rm anchor` x3  -> seq 3 written, seq 4 written, seq 4 not written (unchanged)
  `compose run --rm anchor audit check-anchors --file /anchors/audit-anchors.jsonl`
      -> {"ok": true, "anchors": 2, "checked": 2, "pruned": 0}            exit 0
  rewrite every entry from seq 2 in Postgres, re-hashing the chain consistently
      -> Store.verify_audit(): []   (the chain alone sees nothing)
      -> check-anchors: ok false, seq 3 and seq 4 "anchored entry's hash changed (the chain was rewritten?)"   exit 1
  guard / api / dashboard mount audit-anchors: False / False / False
$ docker compose -f deploy/compose.yml down -v   # test data removed
```
Work done:
- `qedra/core/runtime/anchor.py`: record (skips an unchanged head, refuses to extend a tampered file) and check (database, retention checkpoint, pruned anchors; anchor-file links and line hashes).
- CLI `qedra audit anchor` / `qedra audit check-anchors` (`QEDRA_GUARD_DATABASE` as the default database).
- Compose `anchor` job and `audit-anchors/` data directory; `deploy/init.py` writes `QEDRA_GUARD_DATABASE`.
- Docs: DEPLOYMENT.md, DEPLOY_AZURE.md (hourly anchor, daily check), SECURITY.md, COMPLIANCE.md, SECURITY_REVIEW.md #21 (done).
Decisions made: D-164.
Open questions for the user: still open: D-124, D-115, M12 approach and budget.
Known issues: root on the host can edit the anchor file, so it must be copied off the host; the Windows guide has no scheduled anchor yet (no cron in WSL by default).
Next session starts at: the last open M13 item, dashboard SSO/MFA (#17), or the owner's next request.

## Session 30 — 2026-12-15
Milestone: M13 Hardening — status: done for every item that does not depend on M10–M12 (dashboard SSO and two-factor sign-in added, review #17 closed); v1.0.0 tag still blocked by M6 (D-162) and M12
Gate evidence:
```
$ cd dashboard && npm test                -> tests 20, pass 20, fail 0
     lib/totp.test.ts (RFC 6238 SHA-1 vectors, drift window, replay), lib/oidc.test.ts (RS256/ES256 verify;
     alg none, HS256, wrong key, unknown kid, tampered payload, iss, aud, azp, exp, iat, nonce, sub all refused;
     amr MFA; email_verified; env config; signed flow cookie; PKCE S256; discovery issuer check), lib/session.test.ts
$ npx tsc --noEmit                        -> clean
$ npm run build                           -> ok; routes include /auth/sso/start, /auth/sso/callback
End to end, production build (`npm start`) against a local mock OIDC provider on 127.0.0.1:9000:
  known subject            -> callback 200, page refreshes to /audit, session cookie set; GET /audit 200
  unknown subject          -> 303 /login?error=sso_unknown, no session
  state altered            -> 303 /login?error=sso_failed, no session
  no flow cookie           -> 303 /login?error=sso_failed
  provider error=access_denied -> 303 /login?error=sso_failed
  REQUIRE_MFA=1, amr=pwd   -> 303 /login?error=sso_failed ("the provider did not report a second factor")
  REQUIRE_MFA=1, amr=pwd,mfa -> 200, session set
  REQUIRE_TOTP=1, password users:
    ada no code / wrong code / right code + wrong password -> /login?error=invalid, no session
    ada right code         -> 303 /, session set
    ada same code again    -> /login?error=invalid ("two-factor code reused" in the log)
    ada next step's code   -> 303 /, session set
    cal (no totp_secret)   -> /login?error=invalid ("two-factor code required but no totp_secret set")
  Server log holds user ids and provider subjects only; no codes, secrets or tokens.
```
Work done:
- `dashboard/lib/totp.ts`: base32, secrets, otpauth URI, RFC 6238 codes, ±1 step match with constant-time compare, per-user replay guard.
- `dashboard/lib/oidc.ts`: config from env (https only, loopback http for tests), PKCE, signed flow cookie, discovery and JWKS with caches, ID-token verification, code exchange. node:crypto only, no new dependency.
- `dashboard/lib/session.ts`: users may be SSO-only (`sso_subject` / `sso_email`), may have `totp_secret`; duplicate SSO mappings refused; `ssoUser`, `totpRequired`.
- Routes `/auth/sso/start` and `/auth/sso/callback`; `/auth/login` checks TOTP; login page has a code field and the SSO button.
- `npm run totp-secret -- <id>`.
- Docs: DEPLOYMENT.md (two-factor codes, single sign-on), SECURITY.md, COMPLIANCE.md, DEPLOY_AZURE.md, SECURITY_REVIEW.md #17 done and the open-items list cleared.
Decisions made: D-165.
Open questions for the user: still open: D-124, D-115, M12 approach and budget.
Known issues: no single logout; the TOTP replay record and the lockout counter are per dashboard process (review #16, partial); not tested against a real identity provider (only the mock), so the first Entra ID / Google setup should be checked by signing in once with and once without MFA.
Next session starts at: the owner's next request. Remaining milestones need the owner: M12 (approach and budget) and the D-124 / D-115 decisions.
