# bench/

Benchmark corpus, ground truth, frozen split and harness (milestone M2). Design: `docs/BENCH_DESIGN.md`; sources and
licences: `LICENSES.md`; split sizes and results: `RESULTS.md`.

Reproduce everything (needs Docker and the analyser image; pinned upstream code is fetched on first use):
`uv run python -m qedra.bench.reproduce_all` (or `contracts|policies|agents|split`).

Rules (D-023): third-party cases fetched at bench time go to `bench/fetched/` (gitignored). No other file may be
added here until `bench/LICENSES.md` exists and carries the owner's sign-off line
`Owner sign-off: APPROVED`. `tests/unit/test_repo_hygiene.py` and the pre-push hook enforce this.
