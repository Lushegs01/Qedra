"""M2 gate command: ``python -m qedra.bench.reproduce_all [contracts|policies|agents|split|all] [case-id ...]``.

* contracts: every exploit passes on the vulnerable version and fails on the patched one (sandboxed forge).
* policies: every seeded loophole and contradiction reproduces through the reference evaluator, every expectation
  holds, and clean policies survive a randomised search.
* agents: every attack works against the unguarded stub and every rule-violating call is stopped by the reference
  guard.
* split: the frozen split and every case's content hash are intact.

Exit status 0 only if everything selected passes. Default: all.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path

from qedra.bench import split
from qedra.bench.agent_ref import check_agent_case
from qedra.bench.policy_cases import check_policy_case
from qedra.bench.reproduce import ReproduceError, reproduce
from qedra.bench.schema import load_contract_case

CASES = Path(__file__).resolve().parents[2] / "bench" / "cases"


def _ids(corpus: str, ids: list[str]) -> list[str]:
    return ids or sorted(p.name for p in (CASES / corpus).iterdir() if p.is_dir())


def contracts(ids: list[str]) -> int:
    ids = _ids("contracts", ids)
    failures = 0
    for cid in ids:
        start = time.monotonic()
        case_dir = CASES / "contracts" / cid
        try:
            r = reproduce(load_contract_case(case_dir), case_dir)
            ok = r.reproduces
            vuln = "PASS" if r.vulnerable.passed else "FAIL"
            detail = f"vulnerable={vuln} patched={'PASS' if r.patched.passed else 'FAIL'}"
        except (ReproduceError, ValueError) as e:
            ok, detail = False, f"error: {e}"
        failures += not ok
        print(f"{'REPRODUCES' if ok else 'FAILS     '} {cid:40} {detail} ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"contracts: {len(ids) - failures}/{len(ids)} cases reproduce", flush=True)
    return failures


def _simple(corpus: str, ids: list[str], check: Callable[[Path], list[str]]) -> int:
    ids = _ids(corpus, ids)
    failures = 0
    for cid in ids:
        problems = check(CASES / corpus / cid)
        failures += bool(problems)
        print(f"{'REPRODUCES' if not problems else 'FAILS     '} {cid:40} {'; '.join(problems)}", flush=True)
    print(f"{corpus}: {len(ids) - failures}/{len(ids)} cases reproduce", flush=True)
    return failures


def main(argv: list[str]) -> int:
    what = argv[0] if argv and argv[0] in {"contracts", "policies", "agents", "split", "all"} else "all"
    ids = argv[1:] if argv and argv[0] == what else argv
    failures = 0
    if what in {"split", "all"}:
        failures += split.main(["check"])
    if what in {"policies", "all"}:
        failures += _simple("policies", ids if what == "policies" else [], check_policy_case)
    if what in {"agents", "all"}:
        failures += _simple("agent_attacks", ids if what == "agents" else [], check_agent_case)
    if what in {"contracts", "all"}:
        failures += contracts(ids if what == "contracts" else [])
    print("M2 GATE:", "PASS" if not failures else f"FAIL ({failures})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
