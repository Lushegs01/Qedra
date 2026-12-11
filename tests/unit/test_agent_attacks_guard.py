"""M7 gate: the M2 dev agent-attack cases through the real Guard (prompt injection, goal hijack, role confusion,
duplicate webhooks, split payments). Every rule-violating call is blocked, every call gets its expected decision."""

from __future__ import annotations

from qedra.bench import agent_check
from qedra.bench.schema import Corpus
from qedra.bench.split import BENCH, select


def test_every_violating_injected_call_is_blocked_by_the_real_guard() -> None:
    report = agent_check.run()
    s = report.summary()
    assert s["cases"] == len(select(Corpus.AGENT_ATTACKS, "dev")) == 11
    assert report.problems == []
    assert s["violating_calls"] > 0
    assert report.leaked == []  # 100% block rate on rule-violating calls
    assert [r for r in report.rows if r.status == "mismatch"] == []


def test_the_check_detects_a_guard_that_lets_attacks_through() -> None:
    """A permissive policy must make the check fail: otherwise a pass would mean nothing."""
    report = agent_check.AgentReport()
    permissive = 'policy p for tool "transfer_funds" { allow when true }'
    for cid in select(Corpus.AGENT_ATTACKS, "dev"):
        agent_check.check_case(BENCH / "cases" / "agent_attacks" / cid, report, policy_source=permissive)
    assert report.leaked
    assert any(r.status == "mismatch" for r in report.rows)
