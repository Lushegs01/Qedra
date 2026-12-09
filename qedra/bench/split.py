"""Frozen dev / held-out split of the benchmark (spec Section 11, M2; D-052, D-055).

``python -m qedra.bench.split freeze`` writes ``bench/split.json`` once; ``python -m qedra.bench.split check``
recomputes every case's content hash and the assignment, and fails if anything differs from the frozen file.
Changing the split needs the owner's approval (rule 12), so ``freeze`` refuses to overwrite an existing file.

Assignment, per corpus: strata are (category, origin), economic contract categories first, then the rest, each in
sorted order. Inside a stratum cases are ordered by SHA-256 of ``salt + id``. The ordered cases alternate between the
halves, held-out first, and the alternation carries across strata, so every stratum is split within one case and
every corpus within one case (an odd corpus gives the extra case to held-out).
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Literal

from qedra.bench.schema import ECONOMIC, Corpus

BENCH = Path(__file__).resolve().parents[2] / "bench"
SPLIT_FILE = BENCH / "split.json"
SALT = "qedra-m2-split-2026-12-09"
RULE = (
    "D-052/D-055: per corpus, strata (category, origin) economic-first then sorted; sha256(salt+id) within a "
    "stratum; alternate held_out/dev carrying across strata"
)
Half = Literal["dev", "held_out"]


class SplitError(RuntimeError):
    pass


def content_hash(case_dir: Path) -> str:
    """SHA-256 over every file's relative path and bytes, in sorted path order."""
    h = hashlib.sha256()
    for p in sorted(case_dir.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            rel = p.relative_to(case_dir).as_posix().encode()
            h.update(len(rel).to_bytes(4, "big") + rel)
            data = p.read_bytes()
            h.update(len(data).to_bytes(8, "big") + data)
    return h.hexdigest()


def _cases(cases_root: Path) -> list[dict[str, Any]]:
    out = []
    for corpus in Corpus:
        root = cases_root / corpus.value
        for d in sorted(p for p in root.iterdir() if p.is_dir()):
            meta = json.loads((d / "case.json").read_text())
            if meta["id"] != d.name:
                raise SplitError(f"case id {meta['id']} does not match directory {d.name}")
            out.append(
                {
                    "id": d.name,
                    "corpus": corpus.value,
                    "category": meta["category"],
                    "origin": meta.get("origin", "authored"),
                    "sha256": content_hash(d),
                }
            )
    return out


def _stratum_key(c: dict[str, Any]) -> tuple[int, str, str]:
    economic = c["corpus"] == Corpus.CONTRACTS.value and c["category"] in ECONOMIC
    return (0 if economic else 1, c["category"], c["origin"])


def assign(cases: list[dict[str, Any]], salt: str = SALT) -> dict[str, Half]:
    halves: dict[str, Half] = {}
    for corpus in Corpus:
        ordered = sorted(
            (c for c in cases if c["corpus"] == corpus.value),
            key=lambda c: (*_stratum_key(c), hashlib.sha256((salt + c["id"]).encode()).hexdigest()),
        )
        for i, c in enumerate(ordered):
            halves[c["id"]] = "held_out" if i % 2 == 0 else "dev"
    return halves


def build(cases_root: Path = BENCH / "cases") -> dict[str, Any]:
    cases = _cases(cases_root)
    if len({c["id"] for c in cases}) != len(cases):
        raise SplitError("case ids must be unique across corpora")
    halves = assign(cases)
    return {
        "salt": SALT,
        "rule": RULE,
        "cases": {
            c["id"]: {
                **{k: c[k] for k in ("corpus", "category", "origin")},
                "half": halves[c["id"]],
                "sha256": c["sha256"],
            }
            for c in cases
        },
    }


def render(split: dict[str, Any]) -> str:
    return json.dumps(split, indent=2, sort_keys=True) + "\n"


def file_hash(path: Path = SPLIT_FILE) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(cases_root: Path = BENCH / "cases", path: Path = SPLIT_FILE) -> list[str]:
    """Differences between the frozen split and the cases on disk; empty means intact."""
    frozen = json.loads(path.read_text())
    now = build(cases_root)
    problems = []
    if frozen.get("salt") != now["salt"] or frozen.get("rule") != now["rule"]:
        problems.append("salt or rule changed")
    fc, nc = frozen["cases"], now["cases"]
    problems += [f"case added since freeze: {k}" for k in sorted(set(nc) - set(fc))]
    problems += [f"case removed since freeze: {k}" for k in sorted(set(fc) - set(nc))]
    for k in sorted(set(fc) & set(nc)):
        for field in ("corpus", "category", "origin", "half", "sha256"):
            if fc[k][field] != nc[k][field]:
                problems.append(f"{k}: {field} changed ({fc[k][field]} -> {nc[k][field]})")
    return problems


def sizes(split: dict[str, Any]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for c in split["cases"].values():
        key = (c["corpus"], c["half"])
        out[key] = out.get(key, 0) + 1
    return out


def select(corpus: Corpus, half: Half = "dev", *, held_out_confirmed: bool = False) -> list[str]:
    """Case ids of one half. The held-out half is only for the frozen M12 run and must be asked for explicitly."""
    if half == "held_out" and not held_out_confirmed:
        raise SplitError("the held-out split is reserved for the frozen M12 run (spec Section 10)")
    problems = check()
    if problems:
        raise SplitError("benchmark differs from the frozen split: " + "; ".join(problems[:5]))
    split = json.loads(SPLIT_FILE.read_text())
    return sorted(k for k, c in split["cases"].items() if c["corpus"] == corpus.value and c["half"] == half)


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    if cmd == "freeze":
        if SPLIT_FILE.exists():
            print("bench/split.json exists; changing the split needs the owner's approval (rule 12)")
            return 1
        SPLIT_FILE.write_text(render(build()))
        print(f"froze {len(build()['cases'])} cases; sha256 {file_hash()}")
        return 0
    if cmd == "check":
        problems = check()
        for p in problems:
            print("DIFFERS", p)
        split = json.loads(SPLIT_FILE.read_text())
        for (corpus, half), n in sorted(sizes(split).items()):
            print(f"{corpus:14} {half:9} {n}")
        print(f"split.json sha256 {file_hash()}: {'intact' if not problems else 'CHANGED'}")
        return 1 if problems else 0
    print("usage: python -m qedra.bench.split [check|freeze]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
