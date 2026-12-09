"""Slither output parsers, against real output captured from the M1 samples (tests/fixtures/slither_*.json)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qedra.adapters.evm_code.slither import (
    SlitherOutputError,
    parse_facts_json,
    parse_slither_json,
    parse_upgradeability_json,
    slither_env,
)

FX = Path(__file__).parents[1] / "fixtures"


def _raw(name: str) -> str:
    return (FX / name).read_text()


def test_detectors_parse_real_output() -> None:
    results = parse_slither_json(_raw("slither_samples.json"))
    assert len(results) == 22
    unin = [r for r in results if r.check == "uninitialized-state"]
    assert unin
    assert unin[0].impact == "High"
    assert unin[0].first_location is not None
    assert unin[0].first_location.file.startswith("src/")


def test_failed_run_is_an_error_not_an_empty_result() -> None:
    # S-9: slither exits 255 on findings, so only `success` distinguishes "no findings" from "did not run"
    with pytest.raises(SlitherOutputError, match="failure"):
        parse_slither_json(json.dumps({"success": False, "error": "compile failed", "results": {}}))
    with pytest.raises(SlitherOutputError, match="success"):
        parse_slither_json(json.dumps({"results": {"detectors": []}}))
    with pytest.raises(SlitherOutputError, match="valid JSON"):
        parse_slither_json("Traceback (most recent call last):")


def test_success_with_no_results_is_empty() -> None:
    assert parse_slither_json(json.dumps({"success": True, "error": None, "results": {}})) == ()


def test_malformed_detector_rejected() -> None:
    doc = {"success": True, "error": None, "results": {"detectors": [{"check": "x", "description": 3, "id": "a"}]}}
    with pytest.raises(SlitherOutputError, match="description"):
        parse_slither_json(json.dumps(doc))


def test_upgradeability_parse_real_output() -> None:
    rep = parse_upgradeability_json(_raw("slither_upgradeability_v1_v2.json"))
    assert rep.v2_present
    assert not rep.proxy_present
    assert "order-vars-contracts" in rep.checks()  # S-5: the V1->V2 storage collision
    assert all(r.impact is None for r in rep.results)  # S-9: no impact field in this tool's JSON


def test_facts_parse_real_output() -> None:
    facts = parse_facts_json(_raw("slither_facts_samples.json"))
    s4 = facts["AssemblyLoops"]
    credit = s4.function("_credit(address,uint256)")
    assert credit.state_written == frozenset()  # S-1: the Yul sstore is invisible...
    assert "sstore" in credit.yul_builtins
    assert not credit.facts_complete
    assert not facts["MiniProxy"].function("fallback()").facts_complete  # S-2
    assert facts["BareERC20"].function("transfer(address,uint256)").facts_complete


def test_facts_completeness_claim_is_checked() -> None:
    doc = json.loads(_raw("slither_facts_samples.json"))
    f = next(f for c in doc["contracts"] if c["name"] == "AssemblyLoops" for f in c["functions"] if f["yul_builtins"])
    f["facts_complete"] = True
    with pytest.raises(SlitherOutputError, match="facts_complete"):
        parse_facts_json(json.dumps(doc))


def test_facts_schema_and_duplicates() -> None:
    with pytest.raises(SlitherOutputError, match="schema"):
        parse_facts_json(json.dumps({"contracts": []}))
    doc = json.loads(_raw("slither_facts_samples.json"))
    doc["contracts"].append(doc["contracts"][0])
    with pytest.raises(SlitherOutputError, match="duplicate"):
        parse_facts_json(json.dumps(doc))


def test_slither_env_pins_solc_select() -> None:
    env = slither_env("0.8.20")
    assert env["VIRTUAL_ENV"] == "/opt/slither"
    assert env["SOLC_VERSION"] == "0.8.20"
    with pytest.raises(ValueError, match="solc version"):
        slither_env("latest")
