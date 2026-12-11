"""M6 Verify LLM stages end to end in the sandbox, with a scripted provider (no model, no cost).

The scripted answers are hand-written; these tests check the pipeline (guard, harness generation, Foundry replay,
profit check, fix verification, property validation), never QEDRA's recall. Dev-split case only.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE
from qedra.adapters.evm_code.ingest import ingest
from qedra.adapters.evm_code.scan import ScanConfig
from qedra.adapters.evm_code.verify import LLMSettings, scan_with_llm
from qedra.bench.schema import load_contract_case
from qedra.bench.verify_check import CASES, _fixture, _projects
from qedra.core.llm.budget import Budget
from qedra.core.llm.client import LLMClient
from qedra.core.llm.pricing import Usage
from qedra.core.llm.providers import Completion, Request
from qedra.core.models.verdict import Outcome

pytestmark = pytest.mark.toolchain
CASE = "qa-governance-flash-vote"  # dev split, economic


@pytest.fixture(scope="module", autouse=True)
def _image() -> None:
    if os.environ.get("QEDRA_SKIP_TOOLCHAIN") == "1":
        pytest.skip("QEDRA_SKIP_TOOLCHAIN=1 set explicitly")
    if subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing")


class Scripted:
    name = "scripted"

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = list(replies)
        self.sent: list[Request] = []

    def count_prompt_tokens(self, req: Request) -> int:
        return 20_000

    def complete(self, req: Request) -> Completion:
        self.sent.append(req)
        return Completion(json.dumps(self.replies.pop(0)), Usage(20_000, 2_000), req.model, "end_turn")


ATTACK_OK: dict[str, Any] = {
    "rationale": "Votes count the voter's current balance, so borrowed tokens pass a proposal paying the treasury.",
    "steps": "lender.flashLoan(600_000e18);",
    "runner_functions": (
        "function onFlashLoan(uint256 amount) external {\n"
        "    uint256 loot = token.balanceOf(address(treasury));\n"
        "    uint256 id = governor.propose(address(treasury), "
        "abi.encodeCall(Treasury.pay, (token, address(this), loot)));\n"
        "    governor.vote(id);\n"
        "    governor.execute(id);\n"
        "    token.transfer(address(lender), amount);\n"
        "}"
    ),
    "helper_contracts": "",
}
FIX: dict[str, Any] = {
    "explanation": "Votes use the live balance. Weight them by the balance before the proposal's block.",
    "edits": [
        {
            "path": "src/Governor.sol",
            "search": "p.forVotes += token.balanceOf(msg.sender);",
            "replace": "p.forVotes += token.balanceOfAt(msg.sender, p.snapshotBlock - 1);",
        }
    ],
}


def _setup(tmp: Path) -> tuple[Path, object, object, ScanConfig]:
    case = load_contract_case(CASES / CASE)
    scan, _patched, _exploit, test_path, test_name, solc = _projects(case, CASES / CASE, tmp)
    cfg = ScanConfig(solc=solc, invariant_runs=32, seq_lengths=(1,), halmos_timeout_s=240)
    model = ingest(scan, solc=solc, image=cfg.image, paths=(test_path,))
    return scan, model, _fixture(model, test_path, test_name), cfg


def test_attack_search_feedback_rounds_profit_and_fix_verification() -> None:
    prov = Scripted(
        [
            # round 1: uses a cheatcode, rejected by the guard before compilation
            {**ATTACK_OK, "steps": "vm.prank(address(treasury));\nlender.flashLoan(600_000e18);"},
            # round 2: no callback on the runner, so the flash loan reverts
            {**ATTACK_OK, "runner_functions": ""},
            # round 3: the real attack
            ATTACK_OK,
            FIX,
        ]
    )
    client = LLMClient(prov, Budget(Decimal(2)))
    with tempfile.TemporaryDirectory() as t:
        scan, model, fx, cfg = _setup(Path(t))
        settings = LLMSettings(propose=False, attack=True, attack_rounds=3, fix=True, strip_comments=True)
        report, stages = scan_with_llm(scan, model, fx, cfg, client, settings)  # type: ignore[arg-type]
    assert stages is not None
    assert stages.attack is not None
    assert [r.outcome for r in stages.attack.rounds] == ["rejected", "reverted", "profit"]
    assert "not allowed" in stages.attack.rounds[0].feedback
    # the found attack is a VIOLATED with the generated Foundry test as evidence, replayed in the scan workspace
    hit = next(r for r in report.results if r.checker == "llm-attack-search")
    assert hit.verdict.outcome is Outcome.VIOLATED
    assert hit.attack_source is not None
    assert "test_QEDRA_attacker_profit" in hit.attack_source
    # the fix applies, compiles and stops the attack (the property re-check may stay UNKNOWN; it is reported as is)
    assert len(stages.fixes) == 1
    f = stages.fixes[0]
    assert f.error is None, f.error
    assert (f.applied, f.compiles, f.poc_passes) == (True, True, True)
    assert f.recheck_outcome in {"PROVEN", "UNKNOWN"}
    assert f.verified == (f.recheck_outcome == "PROVEN")
    # the comment-stripped sources reached the model; benchmark hints and the exploit test did not
    sent = "".join(r.user_static + r.user_dynamic for r in prov.sent)
    assert "QEDRA benchmark" not in sent
    assert "FlashGovernance" not in sent
    assert "test_exploit" not in sent
    # cost is the scripted usage at the strong tier's price, 4 calls, within budget
    assert report.cost_usd == client.ledger.cost_usd
    assert len(client.ledger.calls) == 4
    assert client.ledger.cost_usd <= Decimal(2)


def test_property_proposal_validation_and_repair() -> None:
    good = {
        "id": "treasury_keeps_funds",
        "statement": "The treasury's token balance never decreases.",
        "economic": True,
        "rationale": "Only an honest governance vote should move treasury funds.",
        "applies": "true",
        "snapshots": [{"name": "s_t0", "type": "uint256", "expr": "token.balanceOf(address(treasury))"}],
        "helpers": [],
        "predicate": "token.balanceOf(address(treasury)) >= s_t0",
    }
    broken = {**good, "id": "does_not_compile", "predicate": "token.noSuchFunction() > 0"}
    false_now = {**good, "id": "false_at_deployment", "snapshots": [], "predicate": "token.totalSupply() == 0"}
    cheat = {**good, "id": "uses_cheatcode", "snapshots": [], "predicate": "vm.prank(address(0)) == 0"}
    repaired = {**broken, "id": "does_not_compile", "predicate": "token.totalSupply() > 0"}
    prov = Scripted(
        [
            {"properties": [good, broken, false_now, cheat]},
            {"properties": [repaired]},  # cheap repair: fixes one, leaves the others
            {"properties": []},  # strong repair of what is still failing: nothing
        ]
    )
    client = LLMClient(prov, Budget(Decimal(2)))
    with tempfile.TemporaryDirectory() as t:
        scan, model, fx, cfg = _setup(Path(t))
        settings = LLMSettings(propose=True, attack=False, fix=False, strip_comments=True)
        report, stages = scan_with_llm(scan, model, fx, cfg, client, settings)  # type: ignore[arg-type]
    assert stages is not None
    assert stages.proposal is not None
    ids = {t.id for t in stages.proposal.accepted}
    assert ids == {"llm1_treasury_keeps_funds", "llm2_does_not_compile"}
    dropped = dict(stages.proposal.dropped)
    assert dropped["false_at_deployment"].startswith("false right after deployment")
    assert "not allowed" in dropped["uses_cheatcode"] or "cheatcodes" in dropped["uses_cheatcode"]
    assert stages.proposal.repaired == ["llm2_does_not_compile"]
    # the accepted LLM properties were checked like templates; none can be PROVEN without a full Scope
    llm_rows = [r for r in report.results if r.template.origin == "llm"]
    assert {r.template.id for r in llm_rows} == ids
    for r in llm_rows:
        if r.verdict.outcome is Outcome.PROVEN:
            assert r.verdict.scope is not None
    # repairs go to the cheap tier first, then the strong tier for what still fails
    assert [c.tier for c in client.ledger.calls] == ["strong", "cheap", "strong"]
