"""Verify report views (spec 6.7). The fixture is the JSON a real vault-exploit demo run wrote (2026-12-11)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qedra.report.sarif_schema import errors as sarif_errors
from qedra.report.verify import SCHEMA, VerifyReport, _english, to_html, to_markdown, to_sarif

FIXTURE = Path(__file__).parents[1] / "fixtures" / "vault_demo_report.json"


@pytest.fixture
def report() -> VerifyReport:
    return VerifyReport.model_validate_json(FIXTURE.read_text())


def test_json_round_trips_with_schema_key(report: VerifyReport) -> None:
    raw = json.loads(report.to_json())
    assert raw["schema"] == SCHEMA
    assert VerifyReport.model_validate(raw) == report


def test_counts_ignore_templates_that_do_not_apply(report: VerifyReport) -> None:
    assert report.counts() == {"PROVEN": 0, "VIOLATED": 1, "UNKNOWN": 1}


def test_markdown_lists_finding_poc_fix_and_what_was_not_checked(report: VerifyReport) -> None:
    md = to_markdown(report)
    assert "### VIOLATED: `erc4626_depositor_protection` (economic)" in md
    assert "the attacker calls Vault.deposit(14922," in md
    assert "Fix verified (re-check PROVEN): **False**" in md
    assert "## What was NOT checked" in md
    assert "UNKNOWN never means safe" in md


def test_html_escapes_untrusted_text(report: VerifyReport) -> None:
    evil = report.model_copy(update={"project": "<script>alert(1)</script>"})
    page = to_html(evil)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_sarif_is_valid_and_marks_only_violations_as_errors(report: VerifyReport) -> None:
    doc = to_sarif(report, uri_prefix="examples/vault-exploit/project/")
    assert sarif_errors(doc) == []
    results = doc["runs"][0]["results"]
    errors = [r for r in results if r["level"] == "error"]
    assert [r["ruleId"] for r in errors] == ["erc4626_depositor_protection"]
    loc = errors[0]["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"].startswith("examples/vault-exploit/project/src/")
    assert all(r["kind"] != "pass" for r in results)  # nothing in this run was PROVEN


def test_sarif_validator_rejects_a_broken_document() -> None:
    assert sarif_errors({"version": "2.1.0", "runs": [{"results": []}]})  # missing tool


def test_english_strips_paths_and_magnitude_hints() -> None:
    s = _english("qAttacker", "src/V.sol:Vault.deposit(uint256,address)(14922 [1.492e4], 0xabc)")
    assert s == "the attacker calls Vault.deposit(14922, 0xabc)"


def test_sarif_anchors_the_finding_at_the_attacked_vault_not_the_token(report: VerifyReport) -> None:
    doc = to_sarif(report)
    (err,) = [r for r in doc["runs"][0]["results"] if r["level"] == "error"]
    assert err["locations"][0]["physicalLocation"]["region"]["startLine"] == 59  # `contract Vault {`


def test_workflow_annotations_and_summary(report: VerifyReport) -> None:
    from qedra.report.annotate import summary, workflow_commands  # noqa: PLC0415

    doc = to_sarif(report, uri_prefix="examples/vault-exploit/project/")
    cmds = workflow_commands(doc)
    assert any(c.startswith("::error file=examples/vault-exploit/project/src/Vault.sol,line=59,") for c in cmds)
    assert any(c.startswith("::notice ") for c in cmds)  # the UNKNOWN is shown, as a notice
    assert all("\n" not in c for c in cmds)
    md = summary([doc])
    assert "**1 finding(s)**" in md
    assert "erc4626_depositor_protection" in md
    assert "UNKNOWN never means safe" in md


def test_merge_keeps_one_run_per_tool_and_stays_valid(report: VerifyReport) -> None:
    from qedra.report.annotate import merge  # noqa: PLC0415

    a, b = to_sarif(report), to_sarif(report.model_copy(update={"fixture": "Other"}))
    doc = merge([a, b])
    (run,) = doc["runs"]
    assert len(run["results"]) == 2 * len(a["runs"][0]["results"])
    assert len(run["tool"]["driver"]["rules"]) == len(a["runs"][0]["tool"]["driver"]["rules"])
    assert sarif_errors(doc) == []


def test_donation_only_poc_is_anchored_at_the_vault_not_the_token(report: VerifyReport) -> None:
    """The CI-target PoC on PR #2 was a single DemoToken.transfer (a donation); it must still point at the vault."""
    finding = next(p for p in report.properties if p.outcome == "VIOLATED")
    donation = finding.model_copy(update={"poc_steps": [s for s in finding.poc_steps if ".transfer(" in s.call]})
    assert donation.poc_steps, "fixture PoC contains a token transfer"
    r = report.model_copy(update={"properties": [donation if p.id == finding.id else p for p in report.properties]})
    err = next(x for x in to_sarif(r)["runs"][0]["results"] if x["level"] == "error")
    assert err["locations"][0]["physicalLocation"]["region"]["startLine"] == 59
