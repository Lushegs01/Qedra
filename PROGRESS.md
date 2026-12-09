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
