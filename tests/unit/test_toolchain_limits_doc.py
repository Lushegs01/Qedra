"""M1 gate: every caveat in docs/TOOLCHAIN_LIMITS.md names a test that exists, or a documented UNKNOWN/later path."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
DOC = ROOT / "docs" / "TOOLCHAIN_LIMITS.md"
ROW = re.compile(r"^\| ([FHSZV]-\d+b?) \|")
# rows whose last column documents a non-test path (a later milestone, a design decision or a source reading)
DEFERRED = re.compile(r"\bM\d+\b|n/a|harness check|image smoke run|every halmos integration test|by reading source")


def _defined_tests() -> set[str]:
    names: set[str] = set()
    for p in (ROOT / "tests").rglob("test_*.py"):
        names |= set(re.findall(r"^def (test_\w+)", p.read_text(), re.MULTILINE))
    return names


def test_every_caveat_maps_to_an_existing_test_or_documented_path() -> None:
    defined = _defined_tests()
    rows = [line for line in DOC.read_text().splitlines() if ROW.match(line)]
    assert len(rows) >= 40
    for line in rows:
        cid = ROW.match(line).group(1)  # type: ignore[union-attr]
        last = line.rstrip(" |").rsplit("|", 1)[-1]
        named = set(re.findall(r"`(test_\w+)", last))
        missing = named - defined
        assert not missing, f"{cid} names tests that do not exist: {missing}"
        assert named or DEFERRED.search(last), f"{cid} maps to neither a test nor a documented path: {last!r}"
