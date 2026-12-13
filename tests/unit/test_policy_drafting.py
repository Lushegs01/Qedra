"""M11 policy drafting: pipeline mechanics and the approval gate.

The model is a scripted provider replaying fixed answers. These tests show what QEDRA does with a draft (parse,
type-check, repair ladder, analysis, approval, activation); they say nothing about how good a real model's drafts are.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from qedra.core.drafting.draft import draft_policy
from qedra.core.drafting.model import DraftResult, DraftStatus
from qedra.core.drafting.store import DraftRefusedError, DraftState, DraftStore
from qedra.core.llm.budget import Budget
from qedra.core.llm.client import LLMClient
from qedra.core.llm.pricing import Usage
from qedra.core.llm.providers import Completion, ProviderError, Request
from qedra.core.models.context import UserFacts
from qedra.core.plx.ast import TargetKind
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
TOOLS = [
    {
        "name": "transfer_funds",
        "inputSchema": {
            "type": "object",
            "properties": {"amount": {"type": "integer"}, "to": {"type": "string"}, "reference": {"type": "string"}},
            "required": ["amount", "to", "reference"],
        },
    }
]
OVERLAY = {"transfer_funds": {"idempotency_field": "reference", "fields": {"amount": {"money": {"assets": ["NGN"]}}}}}
SOP = "Payouts above 1,000,000 NGN need finance lead approval. No payout may exceed 5,000,000 NGN."

GOOD = """policy payouts for tool "transfer_funds" {
  goal "no payout above the hard cap" within 4 actions
    ensure call.amount <= 5_000_000 NGN
  deny "over hard cap" when call.amount > 5_000_000 NGN
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
"""
# A draft whose rules break its own goal: the cap rule was written as 50M (the goal says 5M) and the approval rule
# was dropped, so a 10M payout by ops is allowed outright.
LOOPHOLE = GOOD.replace('deny "over hard cap" when call.amount > 5_000_000 NGN',
                        'deny "over hard cap" when call.amount > 50_000_000 NGN').replace(
    '  require_approval("finance_lead") when call.amount > 1_000_000 NGN\n', "")  # fmt: skip
SYNTAX_ERROR = GOOD.replace("allow when", "allow if")
TYPE_ERROR = GOOD.replace("call.amount > 1_000_000 NGN", "call.amount > 1_000_000 USD")

OPS = UserFacts(id="u-ops", roles=frozenset({"ops"}), role="ops")
EDITOR = UserFacts(id="u-editor", roles=frozenset({"policy_editor"}), role="policy_editor")
OTHER_EDITOR = UserFacts(id="u-editor-2", roles=frozenset({"policy_editor"}), role="policy_editor")


class Scripted:
    name = "scripted"

    def __init__(self, replies: list[Completion | ProviderError]) -> None:
        self.replies = list(replies)
        self.sent: list[Request] = []

    def count_prompt_tokens(self, req: Request) -> int:
        return 2000

    def complete(self, req: Request) -> Completion:
        self.sent.append(req)
        r = self.replies.pop(0)
        if isinstance(r, ProviderError):
            raise r
        return r


def answer(policy: str, model: str = "claude-opus-5-5", **extra: list[str]) -> Completion:
    body = {"policy": policy, "ambiguities": extra.get("ambiguities", []), "uncovered": extra.get("uncovered", [])}
    return Completion(json.dumps(body), Usage(2000, 600), model, "end_turn")


def client(replies: list[Completion | ProviderError], ceiling: str = "0.50") -> tuple[LLMClient, Scripted]:
    p = Scripted(replies)
    return LLMClient(p, Budget(Decimal(ceiling))), p


def run(replies: list[Completion | ProviderError], ceiling: str = "0.50") -> tuple[DraftResult, Scripted]:
    c, p = client(replies, ceiling)
    return draft_policy(SOP, tool="transfer_funds", tools=TOOLS, overlay=OVERLAY, client=c), p


def engine() -> GuardEngine:
    return GuardEngine(Store(make_engine("sqlite:///:memory:")))


# ---- pipeline ----------------------------------------------------------------------------------------------------


def test_valid_draft_is_checked_and_analysed_but_never_activated() -> None:
    c, p = client([answer(GOOD, uncovered=["call the beneficiary to confirm"])])
    eng = engine()
    res = draft_policy(SOP, tool="transfer_funds", tools=TOOLS, overlay=OVERLAY, client=c)
    assert res.status is DraftStatus.VALID
    assert res.report is not None
    assert res.report.problems == 0
    assert [g.status for g in res.report.goals] == ["no_loophole_within_bound"]
    assert eng.active(TargetKind.TOOL, "transfer_funds") is None  # drafting has no route to activation
    assert any("call the beneficiary" in n for n in res.notes)
    assert res.cost_usd > 0
    assert "<sop>\n" + SOP in p.sent[0].user_dynamic  # SOP sent as delimited data
    assert "call.amount: money (money in ['NGN'])" in p.sent[0].user_static


def test_analysis_reports_a_loophole_the_drafted_rules_leave_against_the_drafted_goal() -> None:
    res, _ = run([answer(LOOPHOLE)])
    assert res.status is DraftStatus.VALID
    assert res.report is not None
    assert res.report.problems == 1
    (g,) = res.report.goals
    assert g.status == "loophole"
    assert g.replayed is True  # the witness was replayed through the runtime engine


def test_syntax_error_is_repaired_on_the_cheap_model_first() -> None:
    res, p = run([answer(SYNTAX_ERROR), answer(GOOD, model="claude-haiku-5-5")])
    assert res.status is DraftStatus.VALID
    assert [(a.prompt, a.tier, a.error is None) for a in res.attempts] == [
        ("draft_policy", "strong", False),
        ("repair_policy", "cheap", True),
    ]
    assert p.sent[1].model == "claude-haiku-5-5"
    assert "PlxSyntaxError" in p.sent[1].user_dynamic


def test_type_error_escalates_to_the_strong_model_then_gives_up_as_invalid() -> None:
    res, p = run([answer(TYPE_ERROR), answer(TYPE_ERROR, model="claude-haiku-5-5"), answer(TYPE_ERROR)])
    assert res.status is DraftStatus.INVALID
    assert [a.tier for a in res.attempts] == ["strong", "cheap", "strong"]
    assert all(a.error and "PlxTypeError" in a.error for a in res.attempts)
    assert res.report is None
    assert [r.model for r in p.sent] == ["claude-opus-5-5", "claude-haiku-5-5", "claude-opus-5-5"]


def test_draft_for_another_tool_is_not_accepted() -> None:
    other = GOOD.replace('tool "transfer_funds"', 'tool "refund"')
    res, _ = run([answer(other), answer(other, model="claude-haiku-5-5"), answer(other)])
    assert res.status is DraftStatus.INVALID
    assert "refund" in (res.error or "")


def test_budget_too_small_fails_without_a_model_call() -> None:
    res, p = run([answer(GOOD)], ceiling="0.001")
    assert res.status is DraftStatus.FAILED
    assert res.error == "budget_exhausted"
    assert p.sent == []


def test_refusal_is_a_failed_draft() -> None:
    res, _ = run([ProviderError("refusal", "declined")])
    assert res.status is DraftStatus.FAILED
    assert res.error == "refusal"


def test_unknown_tool_is_refused_before_any_model_call() -> None:
    c, p = client([answer(GOOD)])
    with pytest.raises(ValueError, match="transfer_funds"):
        draft_policy(SOP, tool="nope", tools=TOOLS, overlay=OVERLAY, client=c)
    assert p.sent == []


def test_markdown_fences_around_the_policy_are_removed() -> None:
    res, _ = run([answer("```plx\n" + GOOD + "```")])
    assert res.status is DraftStatus.VALID


def test_prose_only_goal_is_flagged_for_the_approver() -> None:
    prose = GOOD.replace("    ensure call.amount <= 5_000_000 NGN\n", "")
    res, _ = run([answer(prose)])
    assert res.status is DraftStatus.VALID
    assert any("cannot be checked" in n for n in res.notes)


# ---- approval gate -----------------------------------------------------------------------------------------------


def store_with(text: str) -> tuple[DraftStore, str]:
    res, _ = run([answer(text)])
    s = DraftStore(engine(), tools=TOOLS, overlay=OVERLAY)
    return s, s.submit(res, requested_by=EDITOR.id, now=NOW)


def test_submitted_draft_is_not_active_and_cannot_be_activated_unapproved() -> None:
    s, d = store_with(GOOD)
    assert s.get(d)["state"] == DraftState.DRAFTED
    assert s.engine.active(TargetKind.TOOL, "transfer_funds") is None
    with pytest.raises(DraftRefusedError, match="only an approved draft"):
        s.activate(d, NOW)
    assert s.engine.active(TargetKind.TOOL, "transfer_funds") is None


def test_approval_needs_the_policy_editor_role_and_a_second_person() -> None:
    s, d = store_with(GOOD)
    with pytest.raises(DraftRefusedError, match="policy_editor"):
        s.approve(d, OPS, NOW)
    with pytest.raises(DraftRefusedError, match="maker-checker"):
        s.approve(d, EDITOR, NOW)
    s.approve(d, OTHER_EDITOR, NOW)
    cp = s.activate(d, NOW)
    assert s.engine.active(TargetKind.TOOL, "transfer_funds") is cp
    assert s.get(d)["state"] == DraftState.ACTIVATED
    with pytest.raises(DraftRefusedError):
        s.activate(d, NOW)  # once only


def test_findings_must_be_acknowledged_explicitly() -> None:
    s, d = store_with(LOOPHOLE)
    with pytest.raises(DraftRefusedError, match="1 problem"):
        s.approve(d, OTHER_EDITOR, NOW)
    s.approve(d, OTHER_EDITOR, NOW, accept_findings=True)
    assert s.get(d)["state"] == DraftState.APPROVED


def test_invalid_draft_can_never_be_approved() -> None:
    res, _ = run([answer(TYPE_ERROR), answer(TYPE_ERROR, model="claude-haiku-5-5"), answer(TYPE_ERROR)])
    s = DraftStore(engine(), tools=TOOLS, overlay=OVERLAY)
    d = s.submit(res, requested_by=EDITOR.id, now=NOW)
    with pytest.raises(DraftRefusedError, match="only a valid draft"):
        s.approve(d, OTHER_EDITOR, NOW, accept_findings=True)


def test_rejected_draft_cannot_be_approved_or_activated() -> None:
    s, d = store_with(GOOD)
    s.reject(d, OTHER_EDITOR, NOW, "too loose")
    with pytest.raises(DraftRefusedError):
        s.approve(d, OTHER_EDITOR, NOW)
    with pytest.raises(DraftRefusedError):
        s.activate(d, NOW)


def test_text_changed_after_approval_is_refused_at_activation() -> None:
    from sqlalchemy import update  # noqa: PLC0415

    from qedra.core.drafting.store import drafts  # noqa: PLC0415

    s, d = store_with(GOOD)
    s.approve(d, OTHER_EDITOR, NOW)
    with s.engine.store.tx() as conn:
        conn.execute(update(drafts).where(drafts.c.draft_id == d).values(text=GOOD.replace("5_000_000", "9_000_000")))
    with pytest.raises(DraftRefusedError, match="hash"):
        s.activate(d, NOW)
    assert s.engine.active(TargetKind.TOOL, "transfer_funds") is None


def test_every_transition_is_in_the_audit_log_and_the_chain_verifies() -> None:
    s, d = store_with(GOOD)
    s.approve(d, OTHER_EDITOR, NOW)
    s.activate(d, NOW)
    kinds = [r["kind"] for r in s.engine.store.audit_entries()]
    for k in ("policy_draft_submitted", "policy_draft_approved", "policy_activated", "policy_draft_activated"):
        assert k in kinds
    assert s.engine.store.verify_audit() == []


# ---- CLI ---------------------------------------------------------------------------------------------------------


def test_cli_drafts_submits_and_never_activates(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path  # noqa: PLC0415

    from typer.testing import CliRunner  # noqa: PLC0415

    import qedra.core.llm.client as client_mod  # noqa: PLC0415
    from qedra.cli import app  # noqa: PLC0415

    assert isinstance(tmp_path, Path)
    (tmp_path / "sop.md").write_text(SOP)
    (tmp_path / "tools.json").write_text(json.dumps(TOOLS))
    (tmp_path / "overlay.json").write_text(json.dumps(OVERLAY))
    db = f"sqlite:///{tmp_path / 'guard.db'}"
    monkeypatch.setattr(client_mod, "client_from_env", lambda budget, **_: client([answer(LOOPHOLE)])[0])
    r = CliRunner().invoke(app, [
        "policy", "draft", "--sop", str(tmp_path / "sop.md"), "--tools", str(tmp_path / "tools.json"),
        "--overlay", str(tmp_path / "overlay.json"), "--tool", "transfer_funds", "--out", str(tmp_path / "out"),
        "--database", db, "--requested-by", EDITOR.id,
    ])  # fmt: skip
    assert r.exit_code == 1, r.output  # valid draft, analysis found a loophole
    assert "draft status: valid" in r.output
    assert "submitted for approval as draft" in r.output
    assert (tmp_path / "out" / "transfer_funds.draft.plx").read_text() == LOOPHOLE
    s = DraftStore(GuardEngine(Store(make_engine(db))), tools=TOOLS, overlay=OVERLAY)
    (row,) = s.all()
    assert row["state"] == DraftState.DRAFTED
    assert row["problems"] == 1
    assert s.engine.active(TargetKind.TOOL, "transfer_funds") is None
