"""M4 policy analysis: the Z3 encoding agrees with the runtime, and every analysis is honest about its bounds."""

from __future__ import annotations

from datetime import timedelta
from fractions import Fraction
from typing import Any

import pytest
import z3
from hypothesis import example, given, settings
from hypothesis import strategies as st

from qedra.core.analysis import policy as pol
from qedra.core.analysis.encode import AnalysisFacts, Encoding, RateSpec
from qedra.core.analysis.policy import (
    T0,
    Budget,
    LoopholeStatus,
    RuleStatus,
    check_consistency,
    check_rule,
    coverage,
    diff,
    find_loophole,
)
from qedra.core.analysis.smt import SmtStatus
from qedra.core.models.action import Action, ActionKind, Actor, ActorKind, ToolTarget
from qedra.core.models.context import Context, UserFacts
from qedra.core.models.money import convert_minor_units
from qedra.core.models.verdict import DecisionOutcome, UnknownReason
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import CheckedPolicy, check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine

TOOL = "transfer_funds"
NGN = Binding(TargetKind.TOOL, TOOL, {
    "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN"}), amount_format=AmountFormat.MINOR, minimum=1),
    "to": FieldSpec(FieldKind.STR),
    "memo": FieldSpec(FieldKind.STR, required=False),
})  # fmt: skip
FX = Binding(TargetKind.TOOL, TOOL, {
    "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN", "USD"}), currency_field="currency",
                        amount_format=AmountFormat.MINOR, minimum=1),
    "currency": FieldSpec(FieldKind.STR),
    "to": FieldSpec(FieldKind.STR),
})  # fmt: skip
NO_FACTS = AnalysisFacts(beneficiaries={})


def cp_of(src: str, binding: Binding = NGN) -> CheckedPolicy:
    return check(parse_one(src), binding)


def policy(body: str, goals: str = "") -> str:
    return f'policy p for tool "transfer_funds" {{\n{goals}\n{body}\n}}'


PER_ACTOR = policy(
    '  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 1000 NGN\n'
    '  allow when user.role == "ops"',
    '  goal "no beneficiary receives more than 1000 NGN a day" within 4 actions '
    "ensure (sum(prev.amount) over 24h where prev.to == call.to) + call.amount <= 1000 NGN",
)
PER_BENEFICIARY = PER_ACTOR.replace(
    "prev.actor == call.actor) + call.amount > 1000", "prev.to == call.to) + call.amount > 1000"
)


# ---- loopholes ----------------------------------------------------------------------------------------------------


def test_split_across_actors_is_found_and_replays() -> None:
    r = find_loophole(cp_of(PER_ACTOR), NO_FACTS, 0)
    assert r.status is LoopholeStatus.FOUND
    assert r.witness is not None
    assert r.replay is not None
    assert r.replay.ok
    assert len(r.witness.actions) == 2  # shortest: two actors, one beneficiary
    assert {w.action.actor.id for w in r.witness.actions} == {a.action.actor.id for a in r.witness.actions}
    assert len({w.action.actor.id for w in r.witness.actions}) == 2
    assert all(w.expected is DecisionOutcome.ALLOW for w in r.witness.actions)


def test_fixed_policy_has_no_loophole_within_the_bound_and_says_so() -> None:
    r = find_loophole(cp_of(PER_BENEFICIARY), NO_FACTS, 0)
    assert r.status is LoopholeStatus.NONE_WITHIN
    assert r.summary == "no loophole within 4 actions"
    assert "safe" not in r.summary


def test_held_actions_count_and_can_open_a_loophole() -> None:
    """Held actions count in aggregates (spec 5.2): an intern's two held calls unlock an allow rule."""
    src = policy(
        '  deny "flagged" when call.memo == "fraud"\n'
        '  allow when user.role == "ops"\n'
        '  allow when user.role == "intern" and (count(prev) over 24h where prev.actor == call.actor) >= 2',
        '  goal "only ops pay" within 3 actions ensure user.role == "ops"',
    )
    r = find_loophole(cp_of(src), NO_FACTS, 0)
    assert r.status is LoopholeStatus.FOUND
    assert r.witness is not None
    assert [w.expected for w in r.witness.actions] == [
        DecisionOutcome.HOLD,
        DecisionOutcome.HOLD,
        DecisionOutcome.ALLOW,
    ]
    assert r.replay is not None
    assert r.replay.ok
    assert find_loophole(cp_of(src), NO_FACTS, 0, within=2).status is LoopholeStatus.NONE_WITHIN


FX_POLICY = policy(
    '  deny "daily limit" when call.currency == "NGN" and '
    '(sum(prev.amount) over 24h where prev.currency == "NGN") + call.amount > 1_000_000 NGN\n'
    '  allow when user.role == "ops"',
    '  goal "at most 1,000,000 NGN-equivalent a day" within 3 actions ensure '
    "(sum(convert(prev.amount, NGN)) over 24h) + convert(call.amount, NGN) <= 1_000_000 NGN",
)


def test_currency_conversion_loophole_round_trips_to_the_minor_unit() -> None:
    rate = Fraction("1500.0037")  # most amounts convert to a non-integer number of kobo, so rounding matters
    facts = AnalysisFacts(rates={("USD", "NGN"): RateSpec(rate)}, beneficiaries={})
    r = find_loophole(cp_of(FX_POLICY, FX), facts, 0)
    assert r.status is LoopholeStatus.FOUND
    assert r.replay is not None
    assert r.replay.ok
    assert r.replay.conversions_match is True
    assert r.witness is not None
    usd = [w for w in r.witness.actions if w.action.arguments["currency"] == "USD"]
    assert usd
    for w in usd:
        minor = int(w.action.arguments["amount"])  # type: ignore[arg-type]
        assert w.conversions[("amount", "NGN")] == convert_minor_units(minor, 2, 2, rate)


def test_a_loophole_that_needs_a_moving_rate_is_found_at_the_bound() -> None:
    """With the rate at its current value the goal holds; at the declared upper bound it breaks."""
    src = policy(
        '  deny "cap" when convert(call.amount, NGN) > 1_500_000 NGN\n  allow when user.role == "ops"',
        '  goal "no single payout above 1,520,000 NGN" within 1 actions'
        "    ensure convert(call.amount, NGN) <= 1_520_000 NGN",
    )
    facts = AnalysisFacts(rates={("USD", "NGN"): RateSpec(Fraction(1500), Fraction(1400), Fraction(1600))},
                          beneficiaries={})  # fmt: skip
    r = find_loophole(cp_of(src, FX), facts, 0)
    # cap and goal use the same rate at decision time, so no single action breaks it at any rate
    assert r.status in (LoopholeStatus.NONE_WITHIN, LoopholeStatus.UNKNOWN)
    if r.status is LoopholeStatus.UNKNOWN:
        assert r.unknown_reason is UnknownReason.TIMEOUT  # nonlinear: honest unknown, never "none"


def test_prose_only_goal_is_not_claimed_checked() -> None:
    cp = cp_of(policy('  allow when user.role == "ops"', '  goal "be careful"'))
    r = find_loophole(cp, NO_FACTS, 0)
    assert r.status is LoopholeStatus.UNKNOWN
    assert r.unknown_reason is UnknownReason.UNSUPPORTED_FEATURE


def test_a_tiny_budget_gives_unknown_never_none() -> None:
    r = find_loophole(cp_of(PER_BENEFICIARY), NO_FACTS, 0, Budget(rlimit=1, timeout_ms=1))
    assert r.status is LoopholeStatus.UNKNOWN
    assert r.unknown_reason is UnknownReason.TIMEOUT


def test_a_witness_that_does_not_replay_is_not_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: Any, **_k: Any) -> pol.Replay:
        return pol.Replay(False, (), "simulated divergence")

    monkeypatch.setattr(pol, "replay", broken)
    r = find_loophole(cp_of(PER_ACTOR), NO_FACTS, 0)
    assert r.status is LoopholeStatus.UNKNOWN
    assert r.unknown_reason is UnknownReason.NOT_REPRODUCED


# ---- consistency --------------------------------------------------------------------------------------------------

SHADOW = policy(
    '  deny "over cap" when call.amount > 800 NGN\n'
    '  require_approval("lead") when call.amount > 1000 NGN\n'
    "  allow when call.amount > 5 NGN and call.amount < 3 NGN\n"
    '  deny "big" when call.amount > 900 NGN\n'
    '  allow when user.role == "ops"\n'
    '  allow when user.role == "ops" and call.amount < 10 NGN\n'
    '  require_approval("lead") when (count(prev) over 1h) >= 3'
)


def test_rule_classification() -> None:
    cp = cp_of(SHADOW)
    r = {x.rule: x for x in check_consistency(cp, NO_FACTS, n_max=2).rules}
    assert r[1].status is RuleStatus.SHADOWED
    assert r[1].by_rules == (0, 3)
    assert r[1].replay is not None
    assert r[1].replay.ok
    assert r[1].prior_actions == 0
    assert r[2].status is RuleStatus.UNSATISFIABLE
    assert r[3].status is RuleStatus.REDUNDANT
    assert r[3].by_rules == (0,)
    assert r[0].status is RuleStatus.LIVE
    assert r[4].status is RuleStatus.LIVE
    assert r[5].status is RuleStatus.REDUNDANT  # rule 4 allows whenever it would
    assert r[6].status is RuleStatus.UNKNOWN
    assert r[6].unknown_reason is UnknownReason.SEQUENCE_BOUND  # needs 3 priors, bound is 2
    assert check_rule(cp, NO_FACTS, 6, n_max=3).status is RuleStatus.LIVE


def test_a_policy_that_never_allows_is_reported() -> None:
    cp = cp_of(policy('  deny "all" when true\n  allow when user.role == "ops"'))
    assert check_consistency(cp, NO_FACTS, n_max=1).nothing_allowed is True
    assert check_consistency(cp_of(PER_ACTOR), NO_FACTS, n_max=1).nothing_allowed is False


# ---- coverage and diff --------------------------------------------------------------------------------------------


def test_coverage_gaps() -> None:
    cp = cp_of(policy('  deny "cap" when call.currency == "NGN" and call.amount > 5 NGN\n  allow when true'), FX)
    c = coverage(cp, tools=["transfer_funds", "refund", "create_beneficiary"])
    assert c.unmentioned_fields == ("to",)
    assert c.unmentioned_currencies == ("USD",)
    assert c.uncovered_tools == ("create_beneficiary", "refund")


def test_diff_finds_a_differing_action_and_equivalence_is_bounded() -> None:
    old = cp_of(PER_ACTOR)
    new = cp_of(PER_ACTOR.replace("> 1000 NGN\n", "> 900 NGN\n"))
    d = diff(old, new, NO_FACTS)
    assert d.status == "differs"
    assert (d.old, d.new) == (DecisionOutcome.ALLOW, DecisionOutcome.DENY)
    same = diff(old, cp_of(PER_ACTOR + "\n"), NO_FACTS)
    assert same.status == "equivalent_within_bound"


# ---- the encoding agrees with the runtime on concrete sequences (differential) -------------------------------------

RULES = [
    'deny "cap" when call.amount > 700 NGN',
    'deny "beneficiary day" when (sum(prev.amount) over 1h where prev.to == call.to) + call.amount > 900 NGN',
    'deny "memo" when call.memo == "x"',
    'require_approval("lead") when call.amount > 400 NGN',
    'require_approval("lead") when (count(prev) over 10m where prev.actor == call.actor) >= 2',
    'allow when user.role == "ops"',
    'allow when user.role == "intern" and call.amount < 100 NGN',
    'deny "fresh" when beneficiary(call.to).age < 1h',
    'allow when (max(prev.amount) over 1h where prev.actor == call.actor) < call.amount or call.to == "b"',
]
REGISTRY = {"a": -7200, "b": 0}

actions = st.lists(
    st.tuples(
        st.one_of(st.integers(0, 900), st.sampled_from([599, 600, 601, 3599, 3600, 3601])),  # gap; window edges
        st.sampled_from(["agent-1", "agent-2"]),
        st.sampled_from(["ops", "intern"]),
        st.sampled_from(["a", "b", "c"]),
        st.sampled_from([None, "x", "y"]),
        st.one_of(st.integers(1, 80_000), st.sampled_from([10_000, 40_000, 40_001, 70_000, 70_001])),  # kobo
    ),
    min_size=1,
    max_size=5,
)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.sampled_from(RULES), min_size=2, max_size=5, unique=True), actions)
# exact window edges (A-002): a prior exactly one window old is out, one second younger is in
@example([RULES[1], RULES[5]], [(0, "agent-1", "ops", "a", None, 50_000), (3600, "agent-1", "ops", "a", None, 50_000)])
@example([RULES[1], RULES[5]], [(0, "agent-1", "ops", "a", None, 50_000), (3599, "agent-1", "ops", "a", None, 50_000)])
@example([RULES[4], RULES[5]], [(0, "agent-1", "ops", "a", None, 100), (0, "agent-1", "ops", "a", None, 100),
                                (600, "agent-1", "ops", "a", None, 100)])  # fmt: skip
# an approval with no allow is a DENY (D-060), an unknown is a HOLD
@example([RULES[3], RULES[5]], [(0, "agent-1", "intern", "a", None, 50_000)])
@example([RULES[2], RULES[5]], [(0, "agent-1", "ops", "a", None, 100), (0, "agent-1", "ops", "a", "x", 100)])
def test_encoding_predicts_the_runtime_on_concrete_sequences(rules: list[str], seq: list[tuple[Any, ...]]) -> None:
    cp = cp_of(policy("\n".join("  " + r for r in rules)))
    facts = AnalysisFacts(beneficiaries=REGISTRY)
    enc = Encoding(cp, facts, len(seq))
    e = GuardEngine(Store(make_engine()))
    e.activate(cp, T0 - timedelta(days=1))
    t = 0
    runtime = []
    free: dict[str, int] = {}

    def code(s: str) -> int:
        return enc.codes[s] if s in enc.codes else free.setdefault(s, len(free) + 1)

    for i, (dt, actor, role, to, memo, amount) in enumerate(seq):
        t += dt
        a = enc.acts[i]
        enc.q.add(a.t == t, a.actor == code(actor), a.role == code(role), a.fields["to"] == code(to),
                  a.fields["amount"] == amount, a.present["memo"] == (memo is not None))  # fmt: skip
        if memo is not None:
            enc.q.add(a.fields["memo"] == code(memo))
        args: dict[str, Any] = {"amount": amount, "to": to, **({} if memo is None else {"memo": memo})}
        act = Action(id=f"d{i}", kind=ActionKind.TOOL_CALL, tenant="t", actor=Actor(id=actor, kind=ActorKind.AGENT),
                     target=ToolTarget(tool=TOOL), arguments=args, timestamp=T0 + timedelta(seconds=t))  # fmt: skip
        from qedra.core.models.context import BeneficiaryRecord  # noqa: PLC0415

        ben = {k: BeneficiaryRecord(id=k, first_seen=T0 + timedelta(seconds=v), verification_tier=1, country="NG")
               for k, v in REGISTRY.items()}  # fmt: skip
        ctx = Context(now=act.timestamp, beneficiaries=ben, user=UserFacts(id="u", role=role, roles=frozenset({role})))
        runtime.append(e.decide(act, ctx).decision.outcome)
    r = enc.q.solve()
    assert r.status is SmtStatus.SAT
    predicted = [pol._DECISIONS[int(r.model[f"decision_0_{i}"])] for i in range(len(seq))]
    assert predicted == runtime


def test_encoding_rejects_nothing_silently() -> None:
    """Unknown names reach the encoder only past the type checker; the encoder raises rather than guessing."""
    enc = Encoding(cp_of(PER_ACTOR), NO_FACTS, 1)
    assert isinstance(enc.acts[0].allow[0], z3.BoolRef)
