"""Verify (M5) pieces that need no sandbox: fixture rewriting, harness text, Halmos model decoding, scoring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from qedra.adapters.evm_code import scan as scan_mod
from qedra.adapters.evm_code.halmos import HalmosConfig, HalmosExit, HalmosOutputError, _model
from qedra.adapters.evm_code.harness import (
    SymCall,
    SymPlan,
    Workspace,
    poc_from_model,
    post_exploit_harness,
    sym_values,
)
from qedra.adapters.evm_code.ingest import (
    ContractDef,
    FunctionDef,
    IngestError,
    Span,
    StateVar,
    _compiled_sources,
    fixture_source_for_harness,
)
from qedra.adapters.evm_code.scan import ScanConfig, halmos_scope
from qedra.adapters.evm_code.templates import BY_ID, TEMPLATES
from qedra.bench.verify_check import CaseResult, PropertyRow, _case_outcome, classify_proven
from qedra.core.models.scope import BugRequirement
from qedra.core.models.verdict import UnknownReason

SRC = """contract ExploitTest is Test {
    Token token;
    address player;
    function setUp() public {
        token = new Token();
    }
    function test_exploit() public {
        token.mint();
    }
    function helper() public {}
}
"""


def _span(text: str, start_marker: str, end_marker: str) -> tuple[Span, int]:
    b = text.encode()
    s = b.index(start_marker.encode())
    e = b.index(end_marker.encode(), s) + len(end_marker)
    return Span(s, e - s), b.index(b"{", s)


def _fixture() -> ContractDef:
    setup, setup_h = _span(SRC, "function setUp()", "    }")
    test, test_h = _span(SRC, "function test_exploit()", "    }")
    helper, helper_h = _span(SRC, "function helper()", "{}")
    return ContractDef(
        name="ExploitTest",
        source="test/Exploit.t.sol",
        kind="contract",
        abstract=False,
        bases=("ExploitTest", "Test"),
        abi=(),
        state_vars=(
            StateVar("token", "contract Token", "internal", False),
            StateVar("player", "address", "internal", False),
        ),
        functions=(
            FunctionDef("setUp", "function", "public", False, setup, setup_h),
            FunctionDef("test_exploit", "function", "public", False, test, test_h),
            FunctionDef("helper", "function", "public", False, helper, helper_h),
        ),
    )


# ---- fixture rewriting -----------------------------------------------------------------------------------------------


def test_fixture_rewrite_strips_tests_and_makes_setup_virtual() -> None:
    fs = fixture_source_for_harness(_fixture(), SRC.encode())
    assert fs.removed_tests == ("test_exploit",)
    assert "test_exploit" not in fs.text
    assert "function setUp() public virtual {" in fs.text
    assert "function helper() public {}" in fs.text  # non-test functions stay
    assert fs.accounts == ("token", "player")


def test_fixture_rewrite_keeps_named_tests_for_the_post_exploit_check() -> None:
    fs = fixture_source_for_harness(_fixture(), SRC.encode(), keep=("test_exploit",))
    assert fs.removed_tests == ()
    assert "function test_exploit() public {" in fs.text
    assert "function setUp() public virtual {" in fs.text


def test_fixture_without_setup_is_an_ingest_error() -> None:
    f = _fixture()
    no_setup = ContractDef(f.name, f.source, f.kind, f.abstract, f.bases, f.abi, f.state_vars, f.functions[1:])
    with pytest.raises(IngestError, match="no setUp"):
        fixture_source_for_harness(no_setup, SRC.encode())


# ---- harness text ---------------------------------------------------------------------------------------------------


def _ws() -> Workspace:
    fx = _fixture()
    return Workspace(Path("/nonexistent"), fx, fixture_source_for_harness(fx, SRC.encode()), ">=0.8.20")


def test_post_exploit_harness_runs_the_exploit_then_asserts_each_property() -> None:
    src = post_exploit_harness(_ws(), TEMPLATES, "test_exploit", external=False)
    assert "contract QedraPostExploit is ExploitTest, QedraBase" in src
    assert "qNoFunding = true;" in src
    for t in TEMPLATES:
        body = src.split(f"function test_QEDRA_post_{t.id}()")[1].split("\n    }\n")[0]
        assert body.index("vm.startStateDiffRecording()") < body.index("test_exploit();")
        assert body.index("test_exploit();") < body.index("_qPostExploitOutsiders(")
        assert f'assertTrue({t.predicate}, "QEDRA:{t.id}")' in body
        assert f"if (!({t.applies})) vm.skip(true);" in body
    assert "this.test_exploit()" in post_exploit_harness(_ws(), TEMPLATES, "test_exploit", external=True)


def test_every_harness_overrides_makeaddr_with_a_concrete_address() -> None:
    """H-15 / D-101: Halmos makes vm.addr symbolic, so makeAddr in a fixture's setUp leaves Halmos with no result."""
    from dataclasses import replace  # noqa: PLC0415

    from qedra.adapters.evm_code.harness import SOLIDITY_DIR, makeaddr_override  # noqa: PLC0415

    base = (SOLIDITY_DIR / "QedraBase.sol").read_text()
    body = base.split("function makeAddr(string memory name)")[1].split("}")[0]
    assert "keccak256" in body
    assert "vm.addr" not in body
    ws = _ws()
    assert makeaddr_override(ws) == ""  # no forge-std cheats in the fixture's bases: nothing to resolve
    fx = replace(ws.fixture, bases=("ExploitTest", "Test", "StdCheats", "StdCheatsSafe"))
    ws2 = Workspace(ws.root, fx, ws.fixture_source, ws.pragma)
    src = post_exploit_harness(ws2, TEMPLATES, "test_exploit", external=False)
    assert "override(StdCheatsSafe, QedraBase)" in src
    assert 'import {StdCheatsSafe} from "forge-std/StdCheats.sol";' in src


# ---- Halmos model decoding ------------------------------------------------------------------------------------------


def _plan() -> SymPlan:
    calls = (
        SymCall(0, "token", "Token", "mint()", "1249c58b", False, ()),
        SymCall(1, "token", "Token", "send(address,uint256)", "d0679d34", True, ("address", "uint256")),
    )
    return SymPlan(calls, (), ("token",), (32, 64))


def test_sym_values_maps_halmos_names_back_to_harness_names() -> None:
    v = sym_values({"p_halmos_s1_fn_uint256_0a1f_03": 1, "halmos_s1_a1_uint256_77_05": 9, "other": 4})
    assert v.values == {"s1_fn": 1, "s1_a1": 9}
    assert v.get("absent") == 0


def test_poc_from_model_rebuilds_the_concrete_call() -> None:
    raw = {"halmos_s1_fn_uint256_1_1": 1, "halmos_s1_a0_uint256_1_2": 3, "halmos_s1_a1_uint256_1_3": 500,
           "halmos_s1_sender_uint256_1_4": 1, "halmos_s1_value_uint256_1_5": 7}  # fmt: skip
    (step,) = poc_from_model(_plan(), sym_values(raw), 1)
    assert step.sender == "qAttackerContract"
    assert step.target == "address(token)"
    assert step.calldata == "abi.encodeWithSelector(bytes4(0xd0679d34), _qPool(3), uint256(500))"
    assert step.value == "7"


def test_poc_from_model_rejects_a_call_index_outside_the_plan() -> None:
    with pytest.raises(ValueError, match="no call at step 1"):
        poc_from_model(_plan(), sym_values({"halmos_s1_fn_uint256_1_1": 2}), 1)


# ---- Halmos sequence lengths and scope ----------------------------------------------------------------------------


class _Run:
    def __init__(self, name: str, exit_: HalmosExit) -> None:
        self._o = type("O", (), {"name": name, "exit": exit_, "valid_models": (), "loop_bound_hit": False})()
        self.sandbox = type("S", (), {"stdout": f"log {name}", "stderr": ""})()

    def by_name(self, name: str) -> Any:
        if name != self._o.name:
            raise KeyError(name)
        return self._o


def _fake_halmos(results: dict[int, HalmosExit | str]) -> Any:
    def run(root: Path, cfg: HalmosConfig, *, function: str, **_: Any) -> _Run:
        n = int(function.split("_seq")[1].split("\\", maxsplit=1)[0])
        r = results[n]
        if isinstance(r, str):
            raise HalmosOutputError(r)
        return _Run(function.split("\\", maxsplit=1)[0], r)

    return run


def _halmos(monkeypatch: pytest.MonkeyPatch, results: dict[int, HalmosExit | str]) -> tuple[Any, ...]:
    monkeypatch.setattr(scan_mod, "halmos_test", _fake_halmos(results))
    cfg = ScanConfig(solc="x", seq_lengths=(1, 2))
    return scan_mod._halmos(_ws(), _plan(), BY_ID["no_free_lunch"], cfg, deadline=float("inf"))


def test_a_timeout_after_a_pass_keeps_the_shorter_bounded_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    status, _, n, log, beyond = _halmos(monkeypatch, {1: HalmosExit.PASS, 2: "halmos timed out after 300s"})
    assert (status, n) == ("pass", 1)
    assert log == "log check_QEDRA_no_free_lunch_seq1"  # the proof certificate hashes the passing run's log
    assert beyond.startswith("2 transaction(s) not checked")
    assert halmos_scope(HalmosConfig(loop=2), n, False).max_sequence_length == 1


def test_a_timeout_without_a_pass_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    status, reason, n, _, beyond = _halmos(monkeypatch, {1: "halmos timed out after 300s", 2: HalmosExit.PASS})
    assert (status, reason, n, beyond) == ("unknown", UnknownReason.TIMEOUT, 1, "")


def test_both_lengths_passing_report_the_longer_one(monkeypatch: pytest.MonkeyPatch) -> None:
    status, _, n, _, beyond = _halmos(monkeypatch, {1: HalmosExit.PASS, 2: HalmosExit.PASS})
    assert (status, n, beyond) == ("pass", 2, "")


# ---- benchmark scoring -----------------------------------------------------------------------------------------------


def test_classify_proven() -> None:
    scope = halmos_scope(HalmosConfig(loop=2), 2, False)
    within = BugRequirement(sequence_length=2, call_depth=2)
    longer = BugRequirement(sequence_length=3, call_depth=2)
    assert classify_proven(scope, within, True, checked=True) == "false_proven"
    assert classify_proven(scope, longer, True, checked=True) == "scope_gap"
    assert classify_proven(scope, within, False, checked=True) == "unrelated"
    assert classify_proven(scope, within, None, checked=True) == "unrelated"
    assert classify_proven(scope, within, None, checked=False) == "unclassified"
    # a bug that needs an assumption the proof made is outside its scope
    capital = BugRequirement(sequence_length=1, breaks_assumptions=frozenset({"attacker_callbacks_make_no_calls"}))
    assert classify_proven(scope, capital, True, checked=True) == "scope_gap"


def _row(applies: bool | None, outcome: str) -> PropertyRow:
    return PropertyRow("t", applies, outcome, None, "-", "")


def test_case_outcome() -> None:
    def outcome(rows: list[PropertyRow], found: bool = False) -> str:
        return _case_outcome(CaseResult("c", "logic", False, "authored", rows=rows, found=found))

    assert outcome([_row(True, "VIOLATED")], found=True) == "VIOLATED"
    assert outcome([_row(True, "PROVEN"), _row(False, "UNKNOWN")]) == "PROVEN"
    assert outcome([_row(True, "PROVEN"), _row(True, "UNKNOWN")]) == "UNKNOWN"
    assert outcome([_row(False, "UNKNOWN")]) == "UNKNOWN"  # nothing applies: never counted as proven
    assert outcome([_row(True, "VIOLATED")]) == "UNKNOWN"  # violated, but the patch does not fix it


def test_build_info_with_source_edits_is_rejected(tmp_path: Path) -> None:
    """F-11: AST offsets from edited sources would corrupt the fixture rewrite; never use them."""
    bi = tmp_path / "build-info"
    bi.mkdir()
    doc = {"id": "x", "source_id_to_path": {"0": "test/A.t.sol", "1": "/opt/deps/forge-std/src/Test.sol"},
           "source_edits": {}}  # fmt: skip
    (bi / "a.json").write_text(json.dumps(doc))
    assert _compiled_sources(tmp_path) == frozenset({"test/A.t.sol"})
    doc["source_edits"] = {"0": [{"start": 1, "end": 2, "len": 3}]}
    (bi / "a.json").write_text(json.dumps(doc))
    with pytest.raises(IngestError, match="edited sources"):
        _compiled_sources(tmp_path)


def test_sym_values_rejects_an_ambiguous_model() -> None:
    """H-14: two symbols for one harness name with different values: no PoC is guessed."""
    with pytest.raises(ValueError, match="ambiguous"):
        sym_values({"halmos_s1_fn_uint256_aa_01": 1, "halmos_s1_fn_uint256_bb_02": 2})
    assert sym_values({"halmos_s1_fn_uint256_aa_01": 1, "halmos_s1_fn_uint256_bb_02": 1}).get("s1_fn") == 1


def test_halmos_models_are_keyed_by_full_name() -> None:
    """H-14: halmos 0.3.3 sets variable_name to the text before the first underscore, merging s1_fn, s1_sender..."""
    raw = {"is_valid": True, "model": {
        "a": {"full_name": "halmos_s1_sender_uint256_1_01", "variable_name": "s1", "value": 0},
        "b": {"full_name": "halmos_s1_fn_uint256_2_03", "variable_name": "s1", "value": 2},
    }}  # fmt: skip
    m = _model(raw)
    assert m.values == {"halmos_s1_sender_uint256_1_01": 0, "halmos_s1_fn_uint256_2_03": 2}
    assert sym_values(m.values).get("s1_fn") == 2
