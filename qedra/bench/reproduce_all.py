"""Reproduce every contract case: ``python -m qedra.bench.reproduce_all [case-id ...]``.

Exit status 0 only if every selected case reproduces (exploit passes on the vulnerable
version and fails on the patched one). This is the M2 gate command for the contract corpus.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from qedra.bench.reproduce import ReproduceError, reproduce
from qedra.bench.schema import load_contract_case

CASES = Path(__file__).resolve().parents[2] / "bench" / "cases" / "contracts"


def main(argv: list[str]) -> int:
    ids = argv or sorted(p.name for p in CASES.iterdir() if p.is_dir())
    failures = 0
    for cid in ids:
        start = time.monotonic()
        case_dir = CASES / cid
        try:
            r = reproduce(load_contract_case(case_dir), case_dir)
            ok = r.reproduces
            vuln = "PASS" if r.vulnerable.passed else "FAIL"
            detail = f"vulnerable={vuln} patched={'PASS' if r.patched.passed else 'FAIL'}"
        except (ReproduceError, ValueError) as e:
            ok, detail = False, f"error: {e}"
        failures += not ok
        print(f"{'REPRODUCES' if ok else 'FAILS     '} {cid:40} {detail} ({time.monotonic() - start:.0f}s)", flush=True)
    print(f"{len(ids) - failures}/{len(ids)} cases reproduce")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
