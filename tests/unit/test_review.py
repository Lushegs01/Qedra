"""Payout policy loophole review (`qedra review`): findings, verified fixes, the report, and review-mode drafting."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from qedra.cli import app
from qedra.core.drafting.draft import draft_policy
from qedra.core.drafting.model import DraftStatus
from qedra.report.policy import checked_policy
from qedra.review.analysis import review
from qedra.review.render import PdfError, to_html, to_json, to_pdf
from tests.unit.test_policy_drafting import GOOD, LOOPHOLE, OVERLAY, SOP, TOOLS, answer, client

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "loophole-review"


def _demo() -> tuple[str, object]:
    src = (DEMO / "current-controls.plx").read_text()
    cp = checked_policy(src, tools=json.loads((DEMO / "tools.json").read_text()),
                        overlay=json.loads((DEMO / "overlay.json").read_text()))  # fmt: skip
    return src, cp


def test_demo_controls_have_three_loopholes_each_with_a_verified_fix() -> None:
    src, cp = _demo()
    rv = review(cp, source=src, company="Sample Microfinance Ltd")  # type: ignore[arg-type]
    loops = rv.loopholes
    assert [f.title.split(":", 1)[1].strip()[:3] for f in loops] == ["4.3", "4.4", "4.6"]
    for f in loops:
        assert f.replayed is True  # the runtime reproduced every step's decision
        assert all(s.decision == "ALLOW" for s in f.steps)
        assert f.fix is not None
        assert f.fix.verified is True
    # beneficiary(call.account_number): the registry is keyed on the field the policy uses, not only `to`
    assert not [f for f in rv.findings if f.kind == "unknown"]
    # the per-beneficiary loophole moves more than the limit to one account, every step allowed
    l1 = loops[0]
    accounts = {dict(s.fields)["account_number"] for s in l1.steps}
    assert len(accounts) == 1
    assert l1.totals == ["amount: 2,000,000.01 NGN in total"]


def test_fixed_policy_has_no_loophole() -> None:
    src = (ROOT / "examples" / "payout-agent" / "fixed.plx").read_text()
    d = ROOT / "examples" / "payout-agent"
    cp = checked_policy(src, tools=json.loads((d / "tools.json").read_text()),
                        overlay=json.loads((d / "overlay.json").read_text()))  # fmt: skip
    rv = review(cp, source=src, company="x")
    assert rv.loopholes == []
    assert {g.status for g in rv.goals} == {"no_loophole_within_bound"}


def test_report_is_self_contained_and_escapes_input() -> None:
    src, cp = _demo()
    rv = review(cp, source=src, company="<script>alert(1)</script> Ltd")  # type: ignore[arg-type]
    page = to_html(rv)
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "http://" not in page
    assert "https://" not in page
    assert "Verified fix" in page
    data = json.loads(to_json(rv))
    assert data["schema"] == "qedra.review/1"
    assert len([f for f in data["findings"] if f["kind"] == "loophole"]) == 3


def test_pdf_without_a_browser_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(PdfError, match=r"Chrome could not print|no Chrome"):
        to_pdf("<html></html>", tmp_path / "r.pdf", chrome=str(tmp_path / "no-such-chrome"))


def test_review_mode_drafting_uses_the_review_prompt_with_controls() -> None:
    c, p = client([answer(LOOPHOLE)])
    res = draft_policy(SOP, tool="transfer_funds", tools=TOOLS, overlay=OVERLAY, client=c,
                       controls="Transfers above 50,000,000 NGN are rejected.")  # fmt: skip
    assert res.status is DraftStatus.VALID
    sent = p.sent[0]
    assert "controls the payout system enforces today" in sent.user_dynamic
    assert "50,000,000 NGN are rejected" in sent.user_dynamic
    assert res.report is not None
    assert res.report.problems == 1  # the controls are weaker than the SOP's goal: a loophole


def test_cli_review_from_policy(tmp_path: Path) -> None:
    out = tmp_path / "rev"
    r = CliRunner().invoke(app, ["review", "--company", "Sample Microfinance Ltd", "--policy",
                                 str(DEMO / "current-controls.plx"), "--tools", str(DEMO / "tools.json"),
                                 "--overlay", str(DEMO / "overlay.json"), "--out", str(out), "--no-pdf"])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "3 loophole(s)" in r.output
    assert (out / "review.html").exists()
    assert (out / "review.json").exists()
    assert (out / "policy.plx").exists()


def test_cli_review_needs_exactly_one_source(tmp_path: Path) -> None:
    r = CliRunner().invoke(app, ["review", "--company", "x", "--tools", str(DEMO / "tools.json")])
    assert r.exit_code != 0
    assert GOOD  # imported fixtures stay in use
