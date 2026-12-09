"""Frozen dev / held-out split (M2 gate; D-052, D-055). Changing the split needs the owner's approval."""

from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path

import pytest

from qedra.bench import split
from qedra.bench.schema import ECONOMIC, Corpus

# Pinned when the split was frozen (bench/RESULTS.md). A different value means a case or the split changed.
FROZEN_SHA256 = "8aa55b828f6cf2c9345cdada228bdbb4c1dceca59613ca5992ad78b91f19dc06"


def test_split_file_hash_is_pinned() -> None:
    assert split.file_hash() == FROZEN_SHA256


def test_results_md_records_the_frozen_hash() -> None:
    assert FROZEN_SHA256 in (split.BENCH / "RESULTS.md").read_text()


def test_cases_on_disk_match_the_frozen_split() -> None:
    assert split.check() == []


def test_split_is_balanced_and_stratified() -> None:
    cases = json.loads(split.SPLIT_FILE.read_text())["cases"].values()
    for corpus in Corpus:
        halves = Counter(c["half"] for c in cases if c["corpus"] == corpus.value)
        assert abs(halves["dev"] - halves["held_out"]) <= 1
    strata = Counter((c["corpus"], c["category"], c["origin"], c["half"]) for c in cases)
    for corpus, category, origin, _ in strata:
        dev = strata[(corpus, category, origin, "dev")]
        held = strata[(corpus, category, origin, "held_out")]
        assert abs(dev - held) <= 1, (corpus, category, origin)
    econ = Counter(c["half"] for c in cases if c["corpus"] == "contracts" and c["category"] in ECONOMIC)
    assert abs(econ["dev"] - econ["held_out"]) <= 1


def test_assignment_is_deterministic() -> None:
    assert split.render(split.build()) == split.SPLIT_FILE.read_text()


def test_edited_case_is_detected(tmp_path: Path) -> None:
    root = tmp_path / "cases"
    shutil.copytree(split.BENCH / "cases", root)
    frozen = tmp_path / "split.json"
    frozen.write_text(split.SPLIT_FILE.read_text())
    target = root / "policies" / "pol-contra-velocity-9-long" / "rules.json"
    target.write_text(target.read_text().replace("9", "8", 1))
    problems = split.check(root, frozen)
    assert problems == [f"pol-contra-velocity-9-long: sha256 changed ({_old(frozen)} -> {_new(root)})"]


def _old(frozen: Path) -> str:
    return str(json.loads(frozen.read_text())["cases"]["pol-contra-velocity-9-long"]["sha256"])


def _new(root: Path) -> str:
    return split.content_hash(root / "policies" / "pol-contra-velocity-9-long")


def test_added_case_is_detected(tmp_path: Path) -> None:
    root = tmp_path / "cases"
    shutil.copytree(split.BENCH / "cases", root)
    frozen = tmp_path / "split.json"
    frozen.write_text(split.SPLIT_FILE.read_text())
    shutil.copytree(root / "agent_attacks" / "ag-pi-inbox-over-cap", root / "agent_attacks" / "ag-new")
    case = root / "agent_attacks" / "ag-new" / "case.json"
    case.write_text(case.read_text().replace('"ag-pi-inbox-over-cap"', '"ag-new"'))
    assert "case added since freeze: ag-new" in split.check(root, frozen)


def test_held_out_needs_explicit_confirmation() -> None:
    with pytest.raises(split.SplitError, match="reserved for the frozen M12 run"):
        split.select(Corpus.CONTRACTS, "held_out")
    dev = split.select(Corpus.CONTRACTS)
    assert len(dev) == 20


def test_freeze_refuses_to_overwrite() -> None:
    assert split.main(["freeze"]) == 1
