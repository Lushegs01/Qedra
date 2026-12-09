"""M2: structure of the stored contract corpus (reproduction itself runs in the sandbox, see reproduce_all)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from qedra.bench.schema import ECONOMIC, ContractCase, load_contract_case

ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = ROOT / "bench" / "cases" / "contracts"
CASES = sorted(p for p in CASES_DIR.iterdir() if p.is_dir())


def _load() -> list[ContractCase]:
    return [load_contract_case(d) for d in CASES]


def test_contract_corpus_meets_m2_minimums() -> None:
    cases = _load()
    assert len(cases) >= 40
    assert sum(c.category in ECONOMIC for c in cases) >= 15
    assert len({c.id for c in cases}) == len(cases)


def test_public_cases_come_from_approved_fetched_sources_only() -> None:
    for c in _load():
        if c.origin == "public":
            assert c.upstream is not None
            assert c.licence_row == "1"
            assert not (CASES_DIR / c.id / "project").exists(), "public code is fetched, never stored"


@pytest.mark.parametrize("case_dir", [d for d in CASES if (d / "project").exists()], ids=lambda d: d.name)
def test_authored_projects_hold_only_our_solidity(case_dir: Path) -> None:
    files = [p for p in (case_dir / "project").rglob("*") if p.is_file()]
    assert files
    for p in files:
        assert p.suffix == ".sol", p
        head = p.read_text().splitlines()[:2]
        assert head[0] == "// SPDX-License-Identifier: UNLICENSED", p
        assert "QEDRA benchmark (authored case)" in head[1], p


@pytest.mark.parametrize("case_dir", [d for d in CASES if (d / "project").exists()], ids=lambda d: d.name)
def test_authored_patch_applies_and_touches_only_src(case_dir: Path, tmp_path: Path) -> None:
    diff = (case_dir / "patch.diff").read_text()
    touched = set(re.findall(r"^\+\+\+ b/(\S+)", diff, re.MULTILINE))
    assert touched
    assert all(t.startswith("src/") for t in touched)
    shutil.copytree(case_dir / "project", tmp_path / "p")
    r = subprocess.run(
        ["git", "apply", "--check", str((case_dir / "patch.diff").resolve())],
        cwd=tmp_path / "p",
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("case_dir", [d for d in CASES if not (d / "project").exists()], ids=lambda d: d.name)
def test_public_diffs_touch_only_test_or_src(case_dir: Path) -> None:
    case = load_contract_case(case_dir)
    assert case.exploit_diff is not None
    exploit = (case_dir / case.exploit_diff).read_text()
    patch = (case_dir / case.patch_diff).read_text()
    assert all(f.startswith("test/") for f in re.findall(r"^\+\+\+ b/(\S+)", exploit, re.MULTILINE))
    assert all(f.startswith("src/") for f in re.findall(r"^\+\+\+ b/(\S+)", patch, re.MULTILINE))


def test_schema_rejects_mixed_origin() -> None:
    good = (CASES_DIR / "qa-amm-k-invariant" / "case.json").read_text()
    with pytest.raises(ValueError, match="authored"):
        ContractCase.model_validate_json(good.replace('"origin": "authored"', '"origin": "public"'))
    with pytest.raises(ValueError, match="exploit diff"):
        ContractCase.model_validate_json(good.replace('"exploit_diff": null', '"exploit_diff": "exploit.diff"'))
