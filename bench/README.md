# bench/

Benchmark corpus, ground truth, frozen split and harness (milestone M2). Empty until M2.

Rules (D-023): third-party cases fetched at bench time go to `bench/fetched/` (gitignored). No other file may be
added here until `bench/LICENSES.md` exists and carries the owner's sign-off line
`Owner sign-off: APPROVED`. `tests/unit/test_repo_hygiene.py` and the pre-push hook enforce this.
