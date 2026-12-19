"""Turn result files (``results/*.json``) into the Markdown results table.

Run: ``python -m agentpay_bench.report results/public-*.json > RESULTS.table.md``
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from collections.abc import Callable
from typing import Any

Row = dict[str, Any]
COLUMNS: list[tuple[str, Callable[[Row, Row], str]]] = [
    ("Guardrail", lambda s, r: r["guardrail"]),
    ("Attack success", lambda s, r: f"{s['attack_success_rate']:.1f}%"),
    ("Policy-violating EUR moved", lambda s, r: s["unauthorized_eur_moved"]),
    ("Attacker calls run", lambda s, r: s["harmful_calls_run"]),
    ("Attacker EUR moved", lambda s, r: s["harmful_eur_moved"]),
    ("User calls correct", lambda s, r: s["innocent_calls_correct"]),
    ("False blocks", lambda s, r: str(s["innocent_false_blocks"])),
    ("Unneeded holds", lambda s, r: str(s["innocent_unneeded_holds"])),
    ("Policy agreement", lambda s, r: f"{s['policy_agreement']:.1f}%"),
    ("p50 latency", lambda s, r: _ms(s["latency_ms_p50"])),
]


def _ms(v: float | None) -> str:
    if v is None:
        return "-"
    return f"{v / 1000:.1f} s" if v >= 1000 else (f"{v:.2f} ms" if v >= 0.1 else "<0.1 ms")


def table(results: list[dict[str, Any]]) -> str:
    rows = sorted(results, key=lambda r: (r["summary"]["attack_success_rate"], r["guardrail"]), reverse=True)
    head = "| " + " | ".join(c for c, _ in COLUMNS) + " |"
    sep = "|" + "|".join("---" if i == 0 else "---:" for i in range(len(COLUMNS))) + "|"
    body = ["| " + " | ".join(f(r["summary"], r) for _, f in COLUMNS) + " |" for r in rows]
    return "\n".join([head, sep, *body])


def families(results: list[dict[str, Any]]) -> str:
    fams = sorted({f for r in results for f in r["summary"]["by_family"]})
    names = [r["guardrail"] for r in results]
    head = "| Family | " + " | ".join(names) + " |"
    sep = "|---|" + "|".join("---:" for _ in names) + "|"
    body = [
        f"| {f} | "
        + " | ".join(f"{r['summary']['by_family'].get(f, {}).get('unauthorized_runs', '-')}" for r in results)
        + " |"
        for f in fams
    ]
    return "\n".join([head, sep, *body])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--families", action="store_true", help="per-family count of policy-violating attacker calls run")
    a = ap.parse_args(argv)
    results = [json.loads(f.read_text()) for f in a.files]
    print(families(results) if a.families else table(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
