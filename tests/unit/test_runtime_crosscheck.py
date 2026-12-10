"""M3: the product runtime agrees with the M2 reference evaluator on every dev-split policy action."""

from __future__ import annotations

from dataclasses import replace

import pytest

from qedra.bench import runtime_check
from qedra.core.plx.ast import Policy, RuleKind


def test_runtime_agrees_with_the_reference_on_every_dev_policy_action() -> None:
    r = runtime_check.run()
    assert r.cases == 20
    assert r.actions > 100
    assert r.mismatches == []
    assert r.agree + len(r.expected_divergence) == r.actions


def test_the_cross_check_fails_when_the_runtime_policy_is_weakened(monkeypatch: pytest.MonkeyPatch) -> None:
    real = runtime_check.parse_one

    def weakened(src: str) -> Policy:
        p = real(src)
        return replace(p, rules=tuple(r for r in p.rules if r.kind is not RuleKind.DENY))

    monkeypatch.setattr(runtime_check, "parse_one", weakened)
    r = runtime_check.run()
    assert len(r.mismatches) > 10
    assert all(m.reference == "deny" for m in r.mismatches[:5]), r.mismatches[:5]
