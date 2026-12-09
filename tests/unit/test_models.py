"""Core model honesty rules: what cannot be constructed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from qedra.core.models import (
    Action,
    ActionKind,
    ActionSequenceCounterexample,
    Actor,
    ActorKind,
    Assumption,
    BeneficiaryRecord,
    BugRequirement,
    ChainTxTarget,
    Context,
    Decision,
    DecisionOutcome,
    FloatRejectedError,
    FoundryTestCounterexample,
    MissingFactError,
    Money,
    Outcome,
    ProofCertificate,
    Rate,
    RuleRef,
    Scope,
    StaleRateError,
    SystemReason,
    ToolTarget,
    UnknownReason,
    Verdict,
    asset,
    canonical_json,
    parse_json_exact,
)
from qedra.core.models.action import exact_decimal_str

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
SHA = "0" * 64


def _scope(**kw: object) -> Scope:
    base: dict[str, object] = {
        "max_call_depth": 3,
        "max_loop_iterations": 8,
        "max_sequence_length": 4,
        "fork_block_range": None,
        "time_window": None,
        "currency_set": frozenset({"USDC"}),
        "solver": "halmos",
        "solver_version": "0.0.0-test",
    }
    base.update(kw)
    return Scope.model_validate(base)


def _proof() -> ProofCertificate:
    return ProofCertificate(tool="halmos", tool_version="x", command=("halmos",), log_sha256=SHA)


def _tool_action(**kw: object) -> Action:
    base: dict[str, object] = {
        "kind": ActionKind.TOOL_CALL,
        "tenant": "t1",
        "actor": Actor(id="agent-1", kind=ActorKind.AGENT),
        "target": ToolTarget(tool="transfer_funds"),
        "arguments": {"to": "ben-1", "amount": "1000.00"},
        "money": {"amount": Money.of("1000", "NGN")},
        "timestamp": NOW,
        "idempotency_key": "k1",
    }
    base.update(kw)
    return Action.model_validate(base)


# ---- Verdict -------------------------------------------------------------------------------------


def test_proven_requires_scope_and_proof() -> None:
    with pytest.raises(ValueError, match="Scope"):
        Verdict(subject="p", outcome=Outcome.PROVEN, evidence=_proof())
    with pytest.raises(ValueError, match="ProofCertificate"):
        Verdict(subject="p", outcome=Outcome.PROVEN, scope=_scope())
    v = Verdict(subject="p", outcome=Outcome.PROVEN, scope=_scope(), evidence=_proof())
    assert v.scope is not None


def test_violated_requires_reproduced_counterexample() -> None:
    cx = FoundryTestCounterexample(
        test_file="t.sol", test_name="test_QEDRA_x", replay_command=("forge",), reproduced=False
    )
    with pytest.raises(ValueError, match="reproduced"):
        Verdict(subject="p", outcome=Outcome.VIOLATED, evidence=cx)
    with pytest.raises(ValueError, match="counterexample"):
        Verdict(subject="p", outcome=Outcome.VIOLATED)
    # an unreproduced candidate is an UNKNOWN(not_reproduced), never a VIOLATED
    Verdict(
        subject="p",
        outcome=Outcome.UNKNOWN,
        unknown_reason=UnknownReason.NOT_REPRODUCED,
        evidence=cx,
    )
    ok = cx.model_copy(update={"reproduced": True})
    Verdict(subject="p", outcome=Outcome.VIOLATED, evidence=ok)


def test_loophole_must_replay() -> None:
    seq = ActionSequenceCounterexample(goal="g", actions=(_tool_action(),), reproduced=False)
    with pytest.raises(ValueError, match="reproduced"):
        Verdict(subject="g", outcome=Outcome.VIOLATED, evidence=seq)


def test_unknown_needs_reason_and_no_proof() -> None:
    with pytest.raises(ValueError, match="reason"):
        Verdict(subject="p", outcome=Outcome.UNKNOWN)
    with pytest.raises(ValueError, match="proof"):
        Verdict(
            subject="p",
            outcome=Outcome.UNKNOWN,
            unknown_reason=UnknownReason.TIMEOUT,
            scope=_scope(),
        )


def test_test_name_convention() -> None:
    with pytest.raises(ValueError, match="pattern"):
        FoundryTestCounterexample(test_file="t.sol", test_name="testExploit", replay_command=(), reproduced=True)


# ---- Scope ---------------------------------------------------------------------------------------


def test_scope_covers() -> None:
    s = _scope(assumptions=(Assumption(name="oracle_price_in_range"),))
    assert s.covers(BugRequirement(sequence_length=4))
    assert not s.covers(BugRequirement(sequence_length=5))  # scope gap, not false PROVEN
    assert not s.covers(BugRequirement(call_depth=4))
    assert not s.covers(BugRequirement(breaks_assumptions=frozenset({"oracle_price_in_range"})))
    assert s.covers(BugRequirement(breaks_assumptions=frozenset({"admin_not_compromised"})))
    assert not s.covers(BugRequirement(currencies=frozenset({"DAI"})))
    u = _scope(max_sequence_length="unbounded", max_call_depth="not_applicable")
    # n/a is read conservatively: a bug needing that dimension counts as inside scope
    assert u.covers(BugRequirement(sequence_length=10**6, call_depth=50))


@given(st.integers(0, 50), st.integers(0, 50))
def test_scope_bound_monotone(bound: int, need: int) -> None:
    assert _scope(max_loop_iterations=bound).covers(BugRequirement(loop_iterations=need)) == (need <= bound)


def test_scope_rejects_negative_and_missing_solver() -> None:
    with pytest.raises(ValueError, match=">= 0"):
        _scope(max_call_depth=-1)
    with pytest.raises(ValueError, match="at least 1"):
        _scope(solver="")
    with pytest.raises(ValueError, match="snake_case"):
        Assumption(name="Oracle Is Fine")


def test_scope_is_machine_readable_json() -> None:
    s = _scope(assumptions=(Assumption(name="admin_not_compromised", params={"k": 1}),))
    assert Scope.model_validate_json(s.model_dump_json()) == s


# ---- Decision ------------------------------------------------------------------------------------


def _rule() -> RuleRef:
    return RuleRef(policy="payouts", policy_version="v", rule_index=0, text="allow when ...")


def test_decision_consistency() -> None:
    with pytest.raises(ValueError, match="ALLOW requires"):
        Decision(action_id="a", outcome=DecisionOutcome.ALLOW, policy_version="v", decided_at=NOW)
    with pytest.raises(ValueError, match="DENY requires"):
        Decision(action_id="a", outcome=DecisionOutcome.DENY, policy_version="v", decided_at=NOW)
    with pytest.raises(ValueError, match="HOLD requires"):
        Decision(action_id="a", outcome=DecisionOutcome.HOLD, policy_version="v", decided_at=NOW)
    with pytest.raises(ValueError, match="cannot carry"):
        Decision(
            action_id="a",
            outcome=DecisionOutcome.ALLOW,
            policy_version="v",
            decided_at=NOW,
            fired=(_rule(),),
            required_roles=frozenset({"cfo"}),
        )
    Decision(
        action_id="a",
        outcome=DecisionOutcome.DENY,
        policy_version="v",
        decided_at=NOW,
        system_reason=SystemReason.DEFAULT_DENY,
    )
    Decision(
        action_id="a",
        outcome=DecisionOutcome.HOLD,
        policy_version="v",
        decided_at=NOW,
        unknown_reason=UnknownReason.STALE_RATE,
    )


# ---- Action --------------------------------------------------------------------------------------


def test_action_rejects_floats_and_naive_time() -> None:
    with pytest.raises(ValueError, match=r"float at \$\.amount"):
        _tool_action(arguments={"amount": 1000.5})
    with pytest.raises(ValueError, match=r"float at \$\.nested\[0\]\.x"):
        _tool_action(arguments={"nested": [{"x": 0.1}]})
    with pytest.raises(FloatRejectedError):
        canonical_json({"a": 0.5})
    with pytest.raises(ValueError, match="aware"):
        _tool_action(timestamp=datetime(2026, 1, 1))  # noqa: DTZ001
    with pytest.raises(ValueError, match="does not match"):
        _tool_action(kind=ActionKind.CHAIN_TX)


def test_parse_json_exact_keeps_decimals() -> None:
    v = parse_json_exact('{"amount": 1000.10, "n": 3}')
    assert v == {"amount": Decimal("1000.10"), "n": 3}
    a = _tool_action(arguments=v)
    assert a.arguments["amount"] == Decimal("1000.10")
    with pytest.raises(ValueError, match="non-finite"):
        parse_json_exact('{"a": NaN}')


def test_canonical_hash_semantics() -> None:
    a = _tool_action(arguments={"to": "b", "amount": Decimal("1.50")})
    b = _tool_action(arguments={"amount": Decimal("1.5"), "to": "b"})
    c = _tool_action(arguments={"amount": "1.5", "to": "b"})  # string, not number
    d = _tool_action(arguments={"amount": Decimal("1.51"), "to": "b"})
    assert a.canonical_arguments_hash() == b.canonical_arguments_hash()
    assert a.canonical_arguments_hash() != c.canonical_arguments_hash()
    assert a.canonical_arguments_hash() != d.canonical_arguments_hash()
    assert canonical_json({"b": 1, "a": [True, None]}) == '{"a":[true,null],"b":1}'


def test_dedup_keys() -> None:
    assert _tool_action().dedup_key() == ("t1", "agent-1", "transfer_funds", "k1")
    assert _tool_action(idempotency_key=None).dedup_key() is None
    tx = Action(
        kind=ActionKind.CHAIN_TX,
        tenant="t1",
        actor=Actor(id="treasury-bot", kind=ActorKind.AGENT),
        target=ChainTxTarget.model_validate(
            {"chain_id": 1, "to": "0xabc", "from": "0xDEF", "nonce": 7, "value_wei": 0}
        ),
        timestamp=NOW,
    )
    assert tx.dedup_key() == ("chain", "1", "0xdef", "7")


# ---- Context -------------------------------------------------------------------------------------


def test_context_facts_fail_loudly() -> None:
    ctx = Context(
        now=NOW,
        beneficiaries={
            "b1": BeneficiaryRecord(id="b1", first_seen=NOW - timedelta(hours=3), verification_tier=1, country="NG")
        },
        rates=(
            Rate(
                base=asset("USD"),
                quote=asset("NGN"),
                value="1500",  # type: ignore[arg-type]
                as_of=NOW - timedelta(hours=1),
                max_age=timedelta(minutes=10),
            ),
        ),
    )
    assert ctx.beneficiary("b1").age(NOW) == timedelta(hours=3)
    with pytest.raises(MissingFactError):
        ctx.beneficiary("nobody")
    with pytest.raises(StaleRateError):
        ctx.rate(asset("USD"), asset("NGN"))
    with pytest.raises(MissingFactError):
        ctx.rate(asset("EUR"), asset("NGN"))
    with pytest.raises(MissingFactError):
        ctx.allowlist("counterparties")


def test_canonical_hash_distinguishes_beyond_28_digits() -> None:
    """Regression: Decimal.normalize() rounds at 28 digits and would merge these two amounts."""
    a = _tool_action(arguments={"amount": Decimal("1234567890123456789012345678901.5")})
    b = _tool_action(arguments={"amount": Decimal("1234567890123456789012345678902.5")})
    assert a.canonical_arguments_hash() != b.canonical_arguments_hash()


@given(st.decimals(allow_nan=False, allow_infinity=False, places=None))
def test_exact_decimal_str_round_trips(d: Decimal) -> None:
    s = exact_decimal_str(d)
    assert Decimal(s) == d
    assert "E" not in s
    assert "e" not in s


def test_scope_array_length_assumption() -> None:
    """M1 finding H-2: a halmos PASS explored arrays up to length 2 only."""
    s = _scope(
        max_loop_iterations=8,
        assumptions=(Assumption(name="dynamic_array_lengths", params={"max": 2}),),
    )
    s4_bug = BugRequirement(loop_iterations=6, min_dynamic_array_length=6)
    assert not s.covers(s4_bug)  # scope gap: the PASS says nothing about 6 recipients
    wide = _scope(max_loop_iterations=8, assumptions=(Assumption(name="dynamic_array_lengths", params={"max": 8}),))
    assert wide.covers(s4_bug)  # a PASS here WOULD be a false PROVEN
    no_claim = _scope(max_loop_iterations=8)  # e.g. a checker that states no array limit
    assert no_claim.covers(s4_bug)  # absent assumption => conservative: inside scope
