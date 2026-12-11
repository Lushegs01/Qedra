"""`qedra policy check|loopholes`, binding files, and the commands that honestly refuse (prove, policy draft)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from qedra.cli import _db_url, app
from qedra.core.plx.binding_file import dump_binding, load_binding
from qedra.report.policy import PolicyReport
from qedra.report.sarif_schema import errors as sarif_errors

ROOT = Path(__file__).parents[2]
PAYOUT = ROOT / "examples" / "payout-agent"
TREASURY = ROOT / "examples" / "treasury-agent"
runner = CliRunner()


def _check(*args: str) -> tuple[int, str]:
    r = runner.invoke(app, ["policy", "check", *args])
    return r.exit_code, r.output


def test_naive_payout_policy_fails_with_a_replayed_loophole(tmp_path: Path) -> None:
    sarif = tmp_path / "p.sarif"
    code, out = _check(
        str(PAYOUT / "naive.plx"),
        "--tools",
        str(PAYOUT / "tools.json"),
        "--overlay",
        str(PAYOUT / "overlay.json"),
        "--out",
        str(tmp_path),
        "--sarif",
        str(sarif),
    )
    assert code == 1
    assert "loophole: 2 action(s) break the goal" in out
    rep = PolicyReport.model_validate_json((tmp_path / "naive.policy.json").read_text())
    (goal,) = rep.goals
    assert goal.status == "loophole"
    assert goal.replayed is True
    doc = json.loads(sarif.read_text())
    assert sarif_errors(doc) == []
    assert [r["ruleId"] for r in doc["runs"][0]["results"]] == ["plx-loophole"]


def test_fixed_payout_policy_passes_within_its_bound() -> None:
    code, out = _check(
        str(PAYOUT / "fixed.plx"), "--tools", str(PAYOUT / "tools.json"), "--overlay", str(PAYOUT / "overlay.json")
    )
    assert code == 0, out
    assert "no loophole within 4 actions" in out


def test_treasury_policy_with_binding_and_facts_is_consistent() -> None:
    code, out = _check(
        str(TREASURY / "treasury.plx"),
        "--binding",
        str(TREASURY / "binding.json"),
        "--facts",
        str(TREASURY / "facts.json"),
    )
    assert code == 0, out
    assert "CONTRADICTION" not in out


def test_missing_allowlist_is_reported_as_missing_fact_not_hidden() -> None:
    code, out = _check(str(TREASURY / "treasury.plx"), "--binding", str(TREASURY / "binding.json"))
    assert code == 1  # with no allowlist every action is held: the runtime would allow nothing
    assert "Missing facts: allowlist 'counterparties'" in out


def test_manifest_runs_every_listed_policy(tmp_path: Path) -> None:
    """The repository's manifest (what CI checks): the production policies, which have no findings."""
    sarif = tmp_path / "all.sarif"
    code, out = _check("--manifest", str(ROOT / "qedra-policies.json"), "--sarif", str(sarif))
    assert code == 0, out
    assert out.count("# QEDRA policy analysis") == 2
    assert sarif_errors(json.loads(sarif.read_text())) == []


def test_binding_file_round_trips() -> None:
    b = load_binding(TREASURY / "binding.json")
    assert dump_binding(b) == (TREASURY / "binding.json").read_text()


def test_treasury_binding_file_matches_the_decoder_binding() -> None:
    from qedra.adapters.evm_tx.decode import Decoder, Token  # noqa: PLC0415

    d = Decoder((Token("0x" + "11" * 20, "USDC"), Token("0x" + "22" * 20, "USDT")), {})
    assert d.binding("anvil", {"treasury": "USDC"}) == load_binding(TREASURY / "binding.json")


@pytest.mark.parametrize(
    "argv",
    [
        ["prove", str(ROOT), "--property", "x"],
        ["policy", "draft", "--sop", str(ROOT / "README.md"), "--tools", str(ROOT / "README.md")],
    ],
)
def test_llm_commands_refuse_instead_of_faking(argv: list[str]) -> None:
    r = runner.invoke(app, argv)
    assert r.exit_code == 2
    assert "not available" in r.output


def test_api_database_accepts_a_path_or_a_url(tmp_path: Path) -> None:
    assert _db_url("postgresql://h/db") == "postgresql://h/db"
    assert _db_url(str(tmp_path / "a.db")) == f"sqlite:///{tmp_path / 'a.db'}"
