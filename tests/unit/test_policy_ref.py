"""Reference policy evaluator (D-050): spec 5.2 semantics with A-001 and A-002, and the policy-case checker."""

from __future__ import annotations

import json
import shutil
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from qedra.bench.policy_cases import check_policy_case, load_policy_case
from qedra.bench.policy_ref import Money, Policy, PolicyRefError, ceil_away_from_zero

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "bench" / "cases" / "policies"


def act(
    t: int, minor: int, cur: str = "NGN", *, actor: str = "a1", to: str = "b1", role: str = "ops"
) -> dict[str, Any]:
    return {
        "t": t,
        "actor": actor,
        "tool": "pay",
        "user_role": role,
        "args": {"amount": {"minor": minor, "cur": cur}, "to": to, "currency": cur},
    }


AMT = {"field": "call.amount"}
OPS = {"decision": "allow", "when": {"op": "in", "l": {"field": "user.role"}, "r": {"lit": ["ops"]}}}


def daily(limit_minor: int, window: str = "24h") -> dict[str, Any]:
    total = {
        "op": "add",
        "l": {
            "agg": "sum",
            "expr": {"field": "prev.amount"},
            "window": window,
            "cur": "NGN",
            "where": {"op": "eq", "l": {"field": "prev.actor"}, "r": {"field": "call.actor"}},
        },
        "r": AMT,
    }
    return {
        "decision": "deny",
        "reason": "daily",
        "when": {"op": "gt", "l": total, "r": {"money": str(limit_minor / 100), "cur": "NGN"}},
    }


def decisions(rules: list[dict[str, Any]], seq: list[dict[str, Any]], **extra: Any) -> list[str]:
    return [d.decision for d in Policy({"tool": "pay", "rules": rules, **extra}).decide_sequence(seq, {})]


def test_default_deny_and_precedence() -> None:
    appr = {
        "decision": "require_approval",
        "role": "lead",
        "when": {"op": "gt", "l": AMT, "r": {"money": "10", "cur": "NGN"}},
    }
    deny = {"decision": "deny", "reason": "cap", "when": {"op": "gt", "l": AMT, "r": {"money": "100", "cur": "NGN"}}}
    rules = [OPS, appr, deny]  # declaration order must not matter
    assert decisions(rules, [act(0, 500)]) == ["allow"]
    assert decisions(rules, [act(0, 5000)]) == ["hold"]
    assert decisions(rules, [act(0, 50_000)]) == ["deny"]
    assert decisions(rules, [act(0, 500, role="viewer")]) == ["deny"]  # matches no allow
    assert decisions(list(reversed(rules)), [act(0, 50_000)]) == ["deny"]


def test_window_is_open_at_start_closed_at_now_a002() -> None:
    rules = [daily(1000), OPS]
    # same timestamp counts (A-002): the second same-tick payout sees the first
    assert decisions(rules, [act(5, 600), act(5, 600)]) == ["allow", "deny"]
    # exactly one window later the first payout has left the window
    assert decisions(rules, [act(0, 600), act(86_400, 600)]) == ["allow", "allow"]
    assert decisions(rules, [act(0, 600), act(86_399, 600)]) == ["allow", "deny"]


def test_denied_actions_are_not_counted_but_held_ones_are() -> None:
    appr = {
        "decision": "require_approval",
        "role": "lead",
        "when": {"op": "gt", "l": AMT, "r": {"money": "5", "cur": "NGN"}},
    }
    rules = [daily(1000), appr, OPS]
    # 900 is held (> 5 NGN) and still counts, so the next 200 breaks the 10 NGN limit
    assert decisions(rules, [act(0, 900), act(1, 200)]) == ["hold", "deny"]
    # a denied 5000 does not count, so a following 400 passes the daily check
    assert decisions(rules, [act(0, 5000), act(1, 400)]) == ["deny", "allow"]


def test_conversion_rounds_away_from_zero_a001() -> None:
    assert ceil_away_from_zero(Fraction(-153217, 100)) == -1533
    assert ceil_away_from_zero(Fraction(153201, 100)) == 1533
    assert ceil_away_from_zero(Fraction(-3, 2)) == -2
    p = Policy(
        {
            "tool": "pay",
            "rules": [OPS],
            "rates": {"USD->NGN": {"points": [{"t": 0, "rate": "1500.0001"}], "max_age": "1h"}},
        }
    )
    # 1 cent at 1500.0001 NGN/USD is exactly 1500.0001 kobo, which rounds away from zero to 1501 kobo
    assert p.rates.convert(Money(1, "USD"), "NGN", 0) == Money(1501, "NGN")
    assert p.rates.convert(Money(-1, "USD"), "NGN", 0) == Money(-1501, "NGN")


def test_missing_or_stale_rate_is_unknown_unless_a_deny_fires() -> None:
    conv = {
        "decision": "deny",
        "reason": "cap",
        "when": {"op": "gt", "l": {"convert": AMT, "to": "NGN"}, "r": {"money": "1000000", "cur": "NGN"}},
    }
    viewer = {
        "decision": "deny",
        "reason": "viewer",
        "when": {"op": "eq", "l": {"field": "user.role"}, "r": {"lit": "viewer"}},
    }
    rates = {"USD->NGN": {"points": [{"t": 0, "rate": "1500"}], "max_age": "1h"}}
    assert decisions([conv, OPS], [act(10, 100, "USD")], rates=rates) == ["allow"]
    assert decisions([conv, OPS], [act(7200, 100, "USD")], rates=rates) == ["unknown"]  # stale
    assert decisions([conv, OPS], [act(10, 100, "EUR")], rates=rates) == ["unknown"]  # missing
    assert decisions([conv, viewer, OPS], [act(7200, 100, "USD", role="viewer")], rates=rates) == ["deny"]


def test_history_is_never_repriced() -> None:
    total = {
        "op": "add",
        "l": {"agg": "sum", "expr": {"convert": {"field": "prev.amount"}, "to": "NGN"}, "window": "24h", "cur": "NGN"},
        "r": {"convert": AMT, "to": "NGN"},
    }
    rule = {"decision": "deny", "reason": "d", "when": {"op": "gt", "l": total, "r": {"money": "30", "cur": "NGN"}}}
    rates = {"USD->NGN": {"points": [{"t": 0, "rate": "10"}, {"t": 100, "rate": "1000"}], "max_age": "24h"}}
    # 1 USD at rate 10 is stored as 10 NGN; after the rate jumps to 1000, 1 cent is 10 NGN: total 20 <= 30.
    # Re-pricing the first payout at the new rate would make it 1000 NGN and deny the second.
    assert decisions([rule, OPS], [act(0, 100, "USD"), act(200, 1, "USD")], rates=rates) == ["allow", "allow"]


def test_mixed_currency_comparison_is_a_type_error() -> None:
    bad = {"decision": "deny", "reason": "x", "when": {"op": "gt", "l": AMT, "r": {"money": "1", "cur": "NGN"}}}
    with pytest.raises(PolicyRefError, match="mixed currency"):
        decisions([bad, OPS], [act(0, 100, "USD")])


def test_every_policy_case_reproduces() -> None:
    dirs = sorted(d for d in CASES.iterdir() if d.is_dir())
    assert len(dirs) >= 40
    failures = {d.name: p for d in dirs if (p := check_policy_case(d, search_samples=200))}
    assert not failures


def _mutated(tmp_path: Path, name: str, edit: Any) -> Path:
    d = tmp_path / name
    shutil.copytree(CASES / name, d)
    meta = json.loads((d / "case.json").read_text())
    edit(meta, d)
    (d / "case.json").write_text(json.dumps(meta))
    return d


def test_checker_rejects_a_witness_the_policy_does_not_allow(tmp_path: Path) -> None:
    def edit(meta: dict[str, Any], _: Path) -> None:
        meta["loopholes"][0]["sequence"][0]["user_role"] = "viewer"

    assert any(
        "not every witness action" in p
        for p in check_policy_case(_mutated(tmp_path, "pol-split-actor-daily-ngn", edit))
    )


def test_checker_rejects_a_fix_that_does_not_fix(tmp_path: Path) -> None:
    def edit(meta: dict[str, Any], d: Path) -> None:
        shutil.copy(d / "rules.json", d / "rules_fixed.json")

    assert any("fixed policy still" in p for p in check_policy_case(_mutated(tmp_path, "pol-window-12h-ngn", edit)))


def test_checker_rejects_a_wrong_expected_decision(tmp_path: Path) -> None:
    def edit(meta: dict[str, Any], _: Path) -> None:
        meta["expectations"][0]["decisions"] = ["allow"]

    assert check_policy_case(_mutated(tmp_path, "pol-contra-approval-under-cap", edit))


def test_contradiction_bound_classification() -> None:
    long, _, _ = load_policy_case(CASES / "pol-contra-velocity-9-long")
    short, _, _ = load_policy_case(CASES / "pol-contra-repeat-approval-5")
    assert long.contradictions[0].expected == "sequence_bound"
    assert short.contradictions[0].expected == "found"
