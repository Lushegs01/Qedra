"""M6 Verify LLM stages: the parts that need no sandbox and no model (guard, renaming, inputs, attack text, fixes)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from qedra.adapters.evm_code.attack import PROFIT, AttackProposal, Handle, compile_feedback, interpret
from qedra.adapters.evm_code.fix import Edit, FixError, FixProposal, FixReport, apply_edits
from qedra.adapters.evm_code.ingest import ContractDef, Span
from qedra.adapters.evm_code.llm_inputs import fixture_view, strip_comments
from qedra.adapters.evm_code.proposer import Helper, Proposal, ProposedProperty, Snapshot, to_template
from qedra.adapters.evm_code.solguard import GuardError, attack_code, property_body, property_expression
from qedra.core.llm import prompts

# ---- lexical guard (D-099) -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expr",
    [
        "vault.totalAssets() >= vault.totalSupply()",
        "token.balanceOf(address(vault)) > 0",
        "uint256(vm.load(address(vault), bytes32(uint256(0)))) == 0",
        'keccak256(bytes("ok")) != bytes32(0)',
    ],
)
def test_guard_accepts_view_expressions(expr: str) -> None:
    assert property_expression(expr)


@pytest.mark.parametrize(
    ("expr", "why"),
    [
        ("vm.prank(address(1))", "cheatcodes"),
        ("vm . deal(a, 1)", "cheatcodes"),
        ("x; y", "';'"),
        ("address(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D).balance > 0", "address literals"),
        ("address(uint160(1)) == a", "uint160"),
        ('abi.encode("hevm cheat") .length > 0', "string literal"),
        ("new Token() != Token(address(0))", "`new`"),
        ("console.log(1) == 0", "console"),
        ("   ", "empty"),
    ],
)
def test_guard_rejects_property_expressions(expr: str, why: str) -> None:
    with pytest.raises(GuardError, match=why.strip("`'")[:6]):
        property_expression(expr)


def test_guard_ignores_forbidden_words_inside_comments_and_strings() -> None:
    assert property_expression('a > b /* vm.prank */ // assembly\n && bytes("prank").length == 5')


def test_guard_property_body_and_attack_code() -> None:
    assert property_body("uint256 x = a.balanceOf(b);\nreturn x + 1;")
    with pytest.raises(GuardError, match="must return"):
        property_body("uint256 x = 1;")
    with pytest.raises(GuardError, match="unbalanced"):
        property_body("if (a) { return 1; ")
    with pytest.raises(GuardError, match="function"):
        property_body("function f() {} return 1;")
    attack_code("pool.flashLoan(1e18, address(this));", what="steps")
    for bad in ("assembly { sstore(0, 1) }", "vm.warp(1);", "contract QedraBase {}", "deal(address(this), 1);"):
        with pytest.raises(GuardError):
            attack_code(bad, what="steps")
    # vm.load is a read-only cheatcode, allowed in properties only
    with pytest.raises(GuardError, match="cheatcodes"):
        attack_code("bytes32 v = vm.load(a, 0);", what="steps")


# ---- proposal → template (D-096) -------------------------------------------------------------------------------------


def _pp(**kw: Any) -> ProposedProperty:
    base: dict[str, Any] = {
        "id": "assets_cover_shares",
        "statement": "Assets always cover the share supply.",
        "economic": True,
        "rationale": "r",
        "applies": "vault.totalSupply() > 0",
        "snapshots": [Snapshot(name="s_supply", type="uint256", expr="vault.totalSupply()")],
        "helpers": [Helper(name="h_assets", returns="uint256", body="return vault.totalAssets();")],
        "predicate": "h_assets() >= s_supply && s_supply_extra == 0",
    }
    base.update(kw)
    return ProposedProperty(**base)


def test_to_template_renames_into_private_namespace() -> None:
    t = to_template(_pp(), 3)
    assert t.id == "llm3_assets_cover_shares"
    assert t.origin == "llm"
    assert t.predicate == "_qp3_holds()"
    assert t.applies == "_qp3_applies()"
    assert "qp3_s_supply internal" not in t.helpers  # declared with its type first
    assert "uint256 internal qp3_s_supply;" in t.helpers
    assert "_qp3_h_assets() >= qp3_s_supply" in t.helpers
    # an identifier that merely starts like a snapshot name is left alone
    assert "s_supply_extra == 0" in t.helpers
    assert t.init == "qp3_s_supply = _qp3_s_supply_take();"
    assert "internal view" in t.helpers


@pytest.mark.parametrize(
    "kw",
    [
        {"id": "Bad-Id"},
        {"snapshots": [Snapshot(name="supply", type="uint256", expr="1")]},
        {
            "helpers": [
                Helper(name="h_x", returns="uint256", body="return 1;"),
                Helper(name="h_x", returns="bool", body="return true;"),
            ]
        },
        {"predicate": "vm.prank(a) == 0"},
        {"applies": "true; vault.deposit(1)"},
        {"helpers": [Helper(name="h_x", returns="uint256", body="vault.deposit(1); return 1; } function g() {")]},
    ],
)
def test_to_template_rejects(kw: dict[str, Any]) -> None:
    with pytest.raises(GuardError):
        to_template(_pp(**kw), 0)


def test_snapshot_types_are_closed() -> None:
    with pytest.raises(ValueError, match="literal"):
        Snapshot(name="s_x", type="uint256) internal; function f(", expr="1")  # type: ignore[arg-type]


# ---- LLM inputs (D-097, D-098) ---------------------------------------------------------------------------------------


def test_strip_comments_keeps_strings_and_lines() -> None:
    src = "a = \"// not a comment\"; // gone\n/* multi\nline */ b = '/* kept */';\n"
    out = strip_comments(src)
    assert '"// not a comment"' in out
    assert "'/* kept */'" in out
    assert "gone" not in out
    assert "multi" not in out
    assert out.count("\n") >= 2


FIX_SRC = """// SPDX-License-Identifier: MIT
// QEDRA benchmark: the hint the model must not see
contract ExploitTest is Test {
    Token token;
    address player;
    modifier checkSolvedByPlayer() { _; _isSolved(); }
    function setUp() public {
        token = new Token();
        _fund();
    }
    function _fund() internal { player = makeAddr("player"); }
    function test_exploit() public checkSolvedByPlayer { token.drain(); }
    function _isSolved() private view { assert(token.balanceOf(player) > 0); }
}
"""


def _fixture_def(src: str) -> ContractDef:
    b = src.encode()

    def span(text: str) -> Span:
        i = b.index(text.encode())
        return Span(i, len(text.encode()))

    lines = src.splitlines()
    members = [
        ("VariableDeclaration", "token", span(lines[3].strip())),
        ("VariableDeclaration", "player", span(lines[4].strip())),
        ("ModifierDefinition", "checkSolvedByPlayer", span(lines[5].strip())),
        ("FunctionDefinition", "setUp", span("\n".join(lines[6:10]).strip())),
        ("FunctionDefinition", "_fund", span(lines[10].strip())),
        ("FunctionDefinition", "test_exploit", span(lines[11].strip())),
        ("FunctionDefinition", "_isSolved", span(lines[12].strip())),
    ]
    return ContractDef("ExploitTest", "test/X.t.sol", "contract", False, (), (), (), (), members=tuple(members))


def test_fixture_view_keeps_deployment_only() -> None:
    view = fixture_view(_fixture_def(FIX_SRC), FIX_SRC.encode(), strip=True)
    assert "token = new Token();" in view
    assert "function _fund()" in view  # reached from setUp
    assert "test_exploit" not in view
    assert "_isSolved" not in view
    assert "checkSolvedByPlayer" not in view
    assert "QEDRA benchmark" not in view  # header comment above the contract is dropped
    assert view.rstrip().endswith("}")


def test_fixture_view_requires_set_up() -> None:
    d = _fixture_def(FIX_SRC)
    d2 = ContractDef(
        d.name, d.source, d.kind, False, (), (), (), (), members=tuple(m for m in d.members if m[1] != "setUp")
    )
    with pytest.raises(ValueError, match="setUp"):
        fixture_view(d2, FIX_SRC.encode(), strip=True)


# ---- attack interpretation (D-100) -----------------------------------------------------------------------------------


def test_interpret_outcomes() -> None:
    assert interpret(None)[0] == "tool_error"
    assert interpret({"status": "Failure", "reason": f"QEDRA:{PROFIT.id}: assertion failed", "decoded_logs": []})[
        0
    ] == ("profit")
    revert = (
        "0x08c379a0" + (32).to_bytes(32, "big").hex() + (4).to_bytes(32, "big").hex() + b"nope".hex().ljust(64, "0")
    )
    out, fb = interpret({"status": "Success", "decoded_logs": [f"qedra_attack_revert: {revert}"]})
    assert (out, fb) == ("reverted", "qedraRun() reverted: nope")
    out, fb = interpret({"status": "Success", "decoded_logs": ["qedra_attackers_delta:ETH: -5"]})
    assert out == "no_profit"
    assert "qedra_attackers_delta:ETH: -5" in fb
    # a failure that is not the profit assertion is never counted as a finding
    assert interpret({"status": "Failure", "reason": "setup failed: boom"})[0] == "tool_error"


def test_compile_feedback_targets_the_attack_file() -> None:
    err = (
        "Error (7576): Undeclared identifier.\n  --> test/qedra/QedraAttack.t.sol:40:9:\n   |\n"
        "Error (1): elsewhere\n  --> src/A.sol:1:1:\n"
    )
    fb = compile_feedback(err)
    assert "Undeclared identifier" in fb
    assert "src/A.sol" not in fb


def test_attack_proposal_fields_are_strings() -> None:
    p = AttackProposal(rationale="r", steps="x();", runner_functions="", helper_contracts="")
    assert p.steps == "x();"
    assert Handle("vault", "Vault").type == "Vault"


# ---- fixes -----------------------------------------------------------------------------------------------------------


def test_apply_edits_exact_once_and_allowed(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    f = tmp_path / "src/V.sol"
    f.write_text("a\nb\nb\n")
    diff = apply_edits(tmp_path, [Edit(path="src/V.sol", search="a\n", replace="A\n")], {"src/V.sol"})
    assert f.read_text() == "A\nb\nb\n"
    assert "-a" in diff
    assert "+A" in diff
    with pytest.raises(FixError, match="2 times"):
        apply_edits(tmp_path, [Edit(path="src/V.sol", search="b\n", replace="c\n")], {"src/V.sol"})
    with pytest.raises(FixError, match="not one of"):
        apply_edits(tmp_path, [Edit(path="test/T.sol", search="x", replace="y")], {"src/V.sol"})


def test_fix_verified_needs_every_step() -> None:
    r = FixReport("p", applied=True, compiles=True, poc_passes=True, recheck_outcome="UNKNOWN")
    assert not r.verified
    r.recheck_outcome = "PROVEN"
    assert r.verified
    r.poc_passes = False
    assert not r.verified


from qedra.core.drafting.draft import DraftOutput  # noqa: E402

# ---- prompts: every versioned prompt maps to an output schema and renders with exactly its variables -----------------

PROMPT_OUTPUTS: dict[str, type] = {
    "propose_properties": Proposal,
    "repair_properties": Proposal,
    "attack_search": AttackProposal,
    "propose_fix": FixProposal,
    "draft_policy": DraftOutput,
    "repair_policy": DraftOutput,
    "draft_review": DraftOutput,
    "repair_review": DraftOutput,
}


def test_every_prompt_has_an_output_schema_and_renders() -> None:
    manifest = json.loads((Path(prompts.__file__).parent / "prompts" / "MANIFEST.json").read_text())
    names = set(manifest)
    assert names == set(PROMPT_OUTPUTS)
    for name, out in PROMPT_OUTPUTS.items():
        p = prompts.load(name)
        values = {v: f"<{v}>" for v in p.variables}
        system, static, dynamic = p.render(values)
        assert system
        assert static or dynamic
        with pytest.raises(prompts.PromptError):
            p.render({**values, "not_a_variable": "x"})
        schema = prompts.strict_schema(out)
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
