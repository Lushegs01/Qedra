"""Guard runtime engine (M3 gate): idempotency, approvals, precedence, fail-closed paths, audit tamper detection."""

from __future__ import annotations

import dataclasses
import itertools
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import text

from qedra.core.models.action import Action, ActionKind, Actor, ActorKind, ChainTxTarget, ToolTarget
from qedra.core.models.context import BeneficiaryRecord, ChainFacts, Context, UserFacts
from qedra.core.models.money import CurrencyMismatchError, Money, Rate, asset
from qedra.core.models.verdict import DecisionOutcome, SystemReason, UnknownReason
from qedra.core.plx.ast import BinOp, TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec
from qedra.core.plx.parser import parse, parse_one
from qedra.core.plx.types import check
from qedra.core.runtime import evaluator
from qedra.core.runtime.engine import ApprovalRefusedError, GuardEngine, GuardResult
from qedra.core.runtime.evaluator import _cmp
from qedra.core.runtime.record import M
from qedra.core.runtime.store import Status, Store, make_engine
from tests.unit.test_plx_parser import SPEC_EXAMPLES

T0 = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
TOOL = "transfer_funds"
NGN = Binding(
    TargetKind.TOOL,
    TOOL,
    {
        "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN"}), amount_format=AmountFormat.MAJOR),
        "to": FieldSpec(FieldKind.STR, pii=True),
    },
)
MULTI = Binding(
    TargetKind.TOOL,
    TOOL,
    {
        "amount": FieldSpec(
            FieldKind.MONEY, assets=frozenset({"NGN", "USD"}), currency_field="currency",
            amount_format=AmountFormat.MAJOR,
        ),
        "currency": FieldSpec(FieldKind.STR),
        "to": FieldSpec(FieldKind.STR, pii=True),
    },
)  # fmt: skip
OLD = T0 - timedelta(days=30)
BEN = {
    a: BeneficiaryRecord(id=a, first_seen=OLD, verification_tier=2, country="NG")
    for a in ("0123456789", "0987654321", "5555666677", "1111222233")
}
OPS = UserFacts(id="u-ops", role="ops", roles=frozenset({"ops"}))
LEAD = UserFacts(id="u-lead", role="finance_lead", roles=frozenset({"finance_lead"}))
COMPLIANCE = UserFacts(id="u-comp", roles=frozenset({"compliance"}))
BOTH = UserFacts(id="u-both", roles=frozenset({"finance_lead", "compliance"}))
_ids = itertools.count()


def engine(src: str, binding: Binding = NGN, url: str = "sqlite:///:memory:") -> GuardEngine:
    e = GuardEngine(Store(make_engine(url)))
    e.activate(check(parse_one(src), binding), T0)
    return e


def act(minutes: float, amount: str, to: str = "0123456789", *, key: str | None = None, actor: str = "agent-1",
        tenant: str = "t1", **extra: Any) -> Action:  # fmt: skip
    return Action(
        id=f"a{next(_ids)}", kind=ActionKind.TOOL_CALL, tenant=tenant, actor=Actor(id=actor, kind=ActorKind.AGENT),
        target=ToolTarget(tool=TOOL), arguments={"amount": amount, "to": to, **extra},
        timestamp=T0 + timedelta(minutes=minutes), idempotency_key=key,
    )  # fmt: skip


def ctx(minutes: float, user: UserFacts = OPS, **kw: Any) -> Context:
    return Context(now=T0 + timedelta(minutes=minutes), beneficiaries=BEN, user=user, **kw)


def decide(e: GuardEngine, minutes: float, amount: str, **kw: Any) -> GuardResult:
    user = kw.pop("user", OPS)
    return e.decide(act(minutes, amount, **kw), ctx(minutes, user))


def outcomes(rs: list[GuardResult]) -> list[str]:
    return [r.decision.outcome.value for r in rs]


DAILY = """
policy payouts for tool "transfer_funds" {
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 10_000_000 NGN
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
"""

# ---- spec examples --------------------------------------------------------------------------------------------


def test_spec_payout_example_end_to_end() -> None:
    payouts, _ = parse(SPEC_EXAMPLES)
    e = GuardEngine(Store(make_engine()))
    e.activate(check(payouts, NGN), T0)
    assert decide(e, 1, "500000").decision.outcome is DecisionOutcome.ALLOW
    held = decide(e, 2, "2000000")
    assert held.decision.outcome is DecisionOutcome.HOLD
    assert held.decision.required_roles == {"finance_lead"}
    assert decide(e, 3, "6000000").decision.reason == "over hard cap"
    assert decide(e, 4, "100", to="new-acct-77").decision.reason == "new beneficiary"
    assert decide(e, 5, "100", user=UserFacts(id="v", role="viewer")).decision.system_reason is (
        SystemReason.DEFAULT_DENY
    )


def test_spec_treasury_example_with_simulated_post_state() -> None:
    _, treasury = parse(SPEC_EXAMPLES)
    b = Binding(TargetKind.CHAIN, "ethereum", {}, accounts={"treasury": "USDC"})
    e = GuardEngine(Store(make_engine()))
    e.activate(check(treasury, b), T0)

    def tx(nonce: int, to: str, solvent: bool, change: int) -> GuardResult:
        a = Action(kind=ActionKind.CHAIN_TX, tenant="t1", actor=Actor(id="treasury-bot", kind=ActorKind.AGENT),
                   target=ChainTxTarget.model_validate({"chain_id": 1, "to": to, "from": "0xbot", "nonce": nonce,
                                                        "value_wei": 0}), timestamp=T0)  # fmt: skip
        facts = ChainFacts(invariants={"solvency": solvent},
                           balance_changes={"treasury": Money.of(change, "USDC")})  # fmt: skip
        c = Context(now=T0 + timedelta(minutes=nonce), chain=facts, allowlists={"counterparties": frozenset({"0xdex"})})
        return e.decide(a, c)

    assert tx(1, "0xdex", True, -50_000).decision.outcome is DecisionOutcome.ALLOW
    assert tx(2, "0xdex", False, -50_000).decision.reason == "breaks solvency"
    assert tx(3, "0xdex", True, -100_001).decision.reason == "treasury drain"
    assert tx(4, "0xother", True, -10).decision.required_roles == {"cfo"}
    a = Action(kind=ActionKind.CHAIN_TX, tenant="t1", actor=Actor(id="treasury-bot", kind=ActorKind.AGENT),
               target=ChainTxTarget.model_validate({"chain_id": 1, "to": "0xdex", "from": "0xbot", "nonce": 9,
                                                    "value_wei": 0}), timestamp=T0)  # fmt: skip
    no_sim = e.decide(a, Context(now=T0, allowlists={"counterparties": frozenset({"0xdex"})}))
    assert no_sim.decision.outcome is DecisionOutcome.HOLD  # no post-state: fail closed
    assert no_sim.decision.unknown_reason is UnknownReason.MISSING_FACT


# ---- idempotency (spec 5.4) -------------------------------------------------------------------------------------


def test_same_key_retry_is_deduplicated_and_counted_once() -> None:
    e = engine(DAILY.replace("require_approval", "// require_approval"))
    first = decide(e, 1, "6000000", key="k1")
    retry = decide(e, 2, "6000000", key="k1")
    assert first.decision.outcome is DecisionOutcome.ALLOW
    assert retry.duplicate_of == first.decision.action_id
    assert retry.decision == first.decision
    # counted once: 6M + 4M = 10M is within the limit; had the retry counted, 16M would be denied
    assert decide(e, 3, "4000000", key="k2").decision.outcome is DecisionOutcome.ALLOW
    assert decide(e, 4, "1", key="k3").decision.reason == "daily limit"


def test_same_key_different_arguments_is_a_collision_and_not_counted() -> None:
    e = engine(DAILY.replace("require_approval", "// require_approval"))
    decide(e, 1, "6000000", key="k1")
    col = decide(e, 2, "6000001", key="k1")
    assert col.decision.outcome is DecisionOutcome.DENY
    assert col.decision.system_reason is SystemReason.IDEMPOTENCY_COLLISION
    assert decide(e, 3, "4000000", key="k2").decision.outcome is DecisionOutcome.ALLOW  # 6M + 4M, collision ignored
    kinds = [x["kind"] for x in e.store.audit_entries()]
    assert "idempotent_retry" not in kinds
    assert [x["payload"].get("system_reason") for x in e.store.audit_entries() if x["kind"] == "decision"][1] == (
        "idempotency_collision"
    )


def test_retry_of_a_held_action_returns_its_current_decision() -> None:
    e = engine(DAILY)
    held = decide(e, 1, "2000000", key="k1")
    assert decide(e, 2, "2000000", key="k1").decision.outcome is DecisionOutcome.HOLD
    e.approve("t1", held.decision.action_id, LEAD, ctx(3))
    again = decide(e, 4, "2000000", key="k1")
    assert again.decision.outcome is DecisionOutcome.ALLOW
    assert again.duplicate_of == held.decision.action_id


def test_keys_are_scoped_by_actor_and_tenant_and_calls_without_key_are_distinct() -> None:
    e = engine(DAILY.replace("require_approval", "// require_approval"))
    a = decide(e, 1, "100", key="k1")
    assert decide(e, 2, "100", key="k1", actor="agent-2").duplicate_of is None
    assert decide(e, 3, "100", key="k1", tenant="t2").duplicate_of is None
    assert decide(e, 4, "100").duplicate_of is None
    assert decide(e, 5, "100").duplicate_of is None
    assert decide(e, 6, "100", key="k1").duplicate_of == a.decision.action_id


def test_keys_are_kept_for_the_longest_window_plus_24h() -> None:
    e = engine(DAILY.replace("require_approval", "// require_approval"))
    a = decide(e, 0, "100", key="k1")
    e.purge(T0 + timedelta(hours=47, minutes=59))  # within 24h window + 24h
    assert decide(e, 60 * 47 + 59, "100", key="k1").duplicate_of == a.decision.action_id
    assert e.purge(T0 + timedelta(hours=48, minutes=1)) == 1
    assert decide(e, 60 * 48 + 2, "100", key="k1").duplicate_of is None


def test_chain_dedup_by_chain_from_nonce() -> None:
    src = 'policy p for chain "ethereum" { allow when agent.id == "bot" }'
    e = engine(src, Binding(TargetKind.CHAIN, "ethereum", {}))

    def tx(nonce: int, to: str) -> GuardResult:
        a = Action(kind=ActionKind.CHAIN_TX, tenant="t1", actor=Actor(id="bot", kind=ActorKind.AGENT),
                   target=ChainTxTarget.model_validate({"chain_id": 1, "to": to, "from": "0xAbC", "nonce": nonce,
                                                        "value_wei": 0}), timestamp=T0)  # fmt: skip
        return e.decide(a, Context(now=T0))

    first = tx(7, "0x1")
    assert tx(7, "0x1").duplicate_of == first.decision.action_id  # re-broadcast of the same transaction
    assert tx(7, "0x2").decision.system_reason is SystemReason.IDEMPOTENCY_COLLISION
    assert tx(8, "0x1").duplicate_of is None


# ---- approvals ----------------------------------------------------------------------------------------------------


def test_approval_releases_and_counts_from_release_time() -> None:
    e = engine(DAILY)
    h = decide(e, 1, "2000000")
    r = e.approve("t1", h.decision.action_id, LEAD, ctx(30))
    assert r.decision.outcome is DecisionOutcome.ALLOW
    assert r.status is Status.ALLOWED
    assert {f.text.split(" when")[0] for f in r.decision.fired} == {
        'require_approval("finance_lead")', "allow",
    }  # fmt: skip


def test_held_queue_whose_total_breaks_the_limit_cannot_all_be_approved() -> None:
    lenient = DAILY.replace("10_000_000", "20_000_000")
    e = engine(lenient)
    held = [decide(e, i, "4000000") for i in range(3)]  # 12M held under the lenient policy
    assert outcomes(held) == ["HOLD"] * 3
    e.activate(check(parse_one(DAILY), NGN), T0 + timedelta(minutes=5))  # the 10M limit goes live
    results = e.approve_many("t1", [h.decision.action_id for h in held], LEAD, ctx(10))
    final = [r.decision.outcome.value for r in results if isinstance(r, GuardResult)]
    assert final.count("ALLOW") == 2
    assert final.count("DENY") == 1
    allowed = sum(4_000_000 for f in final if f == "ALLOW")
    assert allowed <= 10_000_000


def test_bulk_approval_runs_in_submission_order_each_seeing_the_last() -> None:
    e = engine(DAILY)
    held = [decide(e, i, amt) for i, amt in enumerate(["4000000", "4000000", "1500000"])]
    decide(e, 3, "900000")  # allowed: 9.5M + 0.9M... counted with the held ones
    ids = [h.decision.action_id for h in reversed(held)]  # given out of order
    res = e.approve_many("t1", ids, LEAD, ctx(10))
    assert [r.decision.action_id for r in res if isinstance(r, GuardResult)] == [h.decision.action_id for h in held]


def test_re_decision_excludes_its_own_held_record() -> None:
    e = engine(DAILY)
    h = decide(e, 1, "6000000")  # alone: 0 + 6M <= 10M; counting itself twice would give 12M
    assert e.approve("t1", h.decision.action_id, LEAD, ctx(2)).decision.outcome is DecisionOutcome.ALLOW


def test_multiple_roles_are_and_and_one_person_can_hold_several() -> None:
    src = DAILY.replace("allow when", 'require_approval("compliance") when call.amount > 1_500_000 NGN\n  allow when')
    e = engine(src)
    a = decide(e, 1, "2000000")
    assert a.decision.required_roles == {"finance_lead", "compliance"}
    r1 = e.approve("t1", a.decision.action_id, LEAD, ctx(2))
    assert r1.decision.outcome is DecisionOutcome.HOLD
    with pytest.raises(ApprovalRefusedError, match="none of the outstanding roles"):
        e.approve("t1", a.decision.action_id, LEAD, ctx(3))
    assert e.approve("t1", a.decision.action_id, COMPLIANCE, ctx(4)).decision.outcome is DecisionOutcome.ALLOW
    b = decide(e, 5, "2000000")
    assert e.approve("t1", b.decision.action_id, BOTH, ctx(6)).decision.outcome is DecisionOutcome.ALLOW


def test_maker_checker() -> None:
    e = engine(DAILY)
    lead_session = UserFacts(id="u-lead", role="finance_lead", roles=frozenset({"finance_lead"}))
    h = decide(e, 1, "2000000", user=lead_session)  # the finance lead's own agent session
    with pytest.raises(ApprovalRefusedError, match="maker-checker"):
        e.approve("t1", h.decision.action_id, LEAD, ctx(2))
    with pytest.raises(ApprovalRefusedError, match="maker-checker"):
        e.approve("t1", h.decision.action_id, UserFacts(id="agent-1", roles=frozenset({"finance_lead"})), ctx(2))
    other = UserFacts(id="u-lead-2", roles=frozenset({"finance_lead"}))
    assert e.approve("t1", h.decision.action_id, other, ctx(3)).decision.outcome is DecisionOutcome.ALLOW
    assert any(x["kind"] == "approval_refused" for x in e.store.audit_entries())

    relaxed = engine(DAILY.replace("{", "{\n  allow_self_approval", 1))
    h2 = decide(relaxed, 1, "2000000", user=lead_session)
    assert relaxed.approve("t1", h2.decision.action_id, LEAD, ctx(2)).decision.outcome is DecisionOutcome.ALLOW


def test_approval_that_no_longer_passes_is_denied_or_reheld() -> None:
    e = engine(DAILY)
    h = decide(e, 1, "2000000", to="0987654321")
    stricter = DAILY.replace("allow when", 'deny "frozen" when call.to == "0987654321"\n  allow when')
    e.activate(check(parse_one(stricter), NGN), T0 + timedelta(minutes=2))
    r = e.approve("t1", h.decision.action_id, LEAD, ctx(3))
    assert r.decision.outcome is DecisionOutcome.DENY
    assert r.decision.reason == "frozen"
    h2 = decide(e, 4, "2000000")
    more = DAILY.replace("allow when", 'require_approval("cfo") when call.amount > 1_000_000 NGN\n  allow when')
    e.activate(check(parse_one(more), NGN), T0 + timedelta(minutes=5))
    r2 = e.approve("t1", h2.decision.action_id, LEAD, ctx(6))
    assert r2.decision.outcome is DecisionOutcome.HOLD
    assert r2.status is Status.HELD
    cfo = UserFacts(id="u-cfo", roles=frozenset({"cfo"}))
    assert e.approve("t1", h2.decision.action_id, cfo, ctx(7)).decision.outcome is DecisionOutcome.ALLOW


def test_expired_and_rejected_holds_do_not_execute_or_count() -> None:
    e = engine(DAILY)
    h = decide(e, 0, "6000000")
    assert decide(e, 1, "5000000").decision.reason == "daily limit"  # held 6M counts
    r = e.approve("t1", h.decision.action_id, LEAD, ctx(60 * 25))
    assert r.decision.system_reason is SystemReason.APPROVAL_EXPIRED
    assert decide(e, 60 * 25 + 1, "5000000").decision.outcome is DecisionOutcome.HOLD  # no longer counted
    h2 = decide(e, 60 * 26, "4000000")  # 5M held + 4M: within the limit, over the approval threshold
    with pytest.raises(ApprovalRefusedError):
        e.reject("t1", h2.decision.action_id, COMPLIANCE, ctx(60 * 26 + 1))
    assert e.reject("t1", h2.decision.action_id, LEAD, ctx(60 * 26 + 2)).status is Status.REJECTED
    with pytest.raises(ApprovalRefusedError, match="not held"):
        e.approve("t1", h2.decision.action_id, LEAD, ctx(60 * 26 + 3))


# ---- precedence ---------------------------------------------------------------------------------------------------

RULES = [
    'deny "cap" when call.amount > 5_000_000 NGN',
    'require_approval("finance_lead") when call.amount > 1_000_000 NGN',
    'require_approval("compliance") when call.to == "5555666677"',
    'deny "blocked" when call.to == "1111222233"',
    'allow when user.role in ["ops", "finance_lead"]',
    "allow when call.amount < 100 NGN",
]


@settings(max_examples=60, deadline=None)
@given(
    order=st.permutations(range(len(RULES))),
    amount=st.sampled_from(["50", "900000", "2000000", "7000000"]),
    to=st.sampled_from(["0123456789", "5555666677", "1111222233"]),
    role=st.sampled_from(["ops", "viewer"]),
)
def test_declaration_order_never_changes_the_outcome(order: list[int], amount: str, to: str, role: str) -> None:
    def run(idx: list[int]) -> tuple[str, frozenset[str], frozenset[str]]:
        src = 'policy p for tool "transfer_funds" {\n' + "\n".join(RULES[i] for i in idx) + "\n}"
        e = engine(src)
        d = e.decide(act(1, amount, to), ctx(1, UserFacts(id="u", role=role))).decision
        return d.outcome.value, d.required_roles, frozenset(f.text for f in d.fired)

    base = run(list(range(len(RULES))))
    assert run(order) == base
    # and the precedence itself: a firing deny wins, then approvals, and nothing passes without an allow
    amt = int(amount)
    if amt > 5_000_000 or to == "1111222233" or (role == "viewer" and amt >= 100):
        assert base[0] == "DENY"
    elif amt > 1_000_000 or to == "5555666677":
        assert base[0] == "HOLD"
    else:
        assert base[0] == "ALLOW"


def test_firing_deny_or_approval_overrides_the_trailing_allow() -> None:
    e = engine('policy p for tool "transfer_funds" {\n deny "x" when call.amount > 5 NGN\n allow when true\n}')
    assert decide(e, 1, "6").decision.outcome is DecisionOutcome.DENY
    e2 = engine(
        'policy p for tool "transfer_funds" {\n require_approval("r") when call.amount > 5 NGN\n allow when true\n}'
    )
    assert decide(e2, 1, "6").decision.outcome is DecisionOutcome.HOLD


def test_input_matching_no_allow_is_denied_even_when_an_approval_fires() -> None:
    e = engine(
        'policy p for tool "transfer_funds" {\n require_approval("r") when true\n allow when user.role == "ops"\n}'
    )
    d = decide(e, 1, "1", user=UserFacts(id="v", role="viewer")).decision
    assert d.outcome is DecisionOutcome.DENY
    assert d.system_reason is SystemReason.DEFAULT_DENY
    assert decide(e, 2, "1").decision.outcome is DecisionOutcome.HOLD


# ---- fail closed --------------------------------------------------------------------------------------------------


def test_no_policy_schema_violations_and_wrong_types_are_denied() -> None:
    e = engine(DAILY)
    other = Action(kind=ActionKind.TOOL_CALL, tenant="t1", actor=Actor(id="a", kind=ActorKind.AGENT),
                   target=ToolTarget(tool="refund"), arguments={}, timestamp=T0)  # fmt: skip
    assert e.decide(other, ctx(1)).decision.system_reason is SystemReason.NO_POLICY
    cases: tuple[dict[str, Any], ...] = (
        {"amount": "10"},  # missing 'to'
        {"amount": 10.5, "to": "0123456789"},  # float: rejected by the Action model itself
        {"amount": "10.001", "to": "0123456789"},  # finer than kobo
        {"amount": True, "to": "0123456789"},
        {"amount": "10", "to": 123},
        {"amount": "10", "to": "0123456789", "extra": 1},
        {"amount": "ten", "to": "0123456789"},
    )
    for args in cases:
        try:
            a = Action(kind=ActionKind.TOOL_CALL, tenant="t1", actor=Actor(id="a", kind=ActorKind.AGENT),
                       target=ToolTarget(tool=TOOL), arguments=args, timestamp=T0)  # fmt: skip
        except ValueError:
            continue  # refused before reaching Guard: also closed
        d = e.decide(a, ctx(1)).decision
        assert d.outcome is DecisionOutcome.DENY, args
        assert d.system_reason is SystemReason.SCHEMA_VIOLATION, args


def test_currency_outside_the_binding_is_denied() -> None:
    e = engine('policy p for tool "transfer_funds" { allow when true }', MULTI)
    d = e.decide(act(1, "10", currency="EUR"), ctx(1)).decision
    assert d.system_reason is SystemReason.SCHEMA_VIOLATION


def test_missing_and_stale_facts_hold() -> None:
    fx = """policy p for tool "transfer_funds" {
      deny "cap" when convert(call.amount, NGN) > 5_000_000 NGN
      deny "low tier" when beneficiary(call.to).tier < 1
      allow when user.role == "ops"
    }"""
    e = engine(fx, MULTI)
    rate = Rate(base=asset("USD"), quote=asset("NGN"), value="1500", as_of=T0, max_age=timedelta(hours=1))  # type: ignore[arg-type]
    ok = e.decide(act(1, "100", currency="USD"), ctx(1, rates=(rate,)))
    assert ok.decision.outcome is DecisionOutcome.ALLOW
    stale = e.decide(act(90, "100", currency="USD"), ctx(90, rates=(rate,)))
    assert stale.decision.outcome is DecisionOutcome.HOLD
    assert stale.decision.unknown_reason is UnknownReason.STALE_RATE
    missing = e.decide(act(2, "100", currency="USD"), ctx(2))
    assert missing.decision.unknown_reason is UnknownReason.MISSING_FACT
    no_record = e.decide(act(3, "100", to="unregistered", currency="NGN"), ctx(3))
    assert no_record.decision.outcome is DecisionOutcome.HOLD
    no_role = e.decide(act(4, "100", currency="NGN"), ctx(4, UserFacts(id="x")))
    assert no_role.decision.outcome is DecisionOutcome.HOLD
    # but a firing deny still wins over an unknown elsewhere
    big = e.decide(act(5, "6000000", to="unregistered", currency="NGN"), ctx(5))
    assert big.decision.outcome is DecisionOutcome.DENY


def test_engine_errors_deny(monkeypatch: pytest.MonkeyPatch) -> None:
    e = engine(DAILY)

    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("evaluator bug")

    monkeypatch.setattr(evaluator.CompiledPolicy, "evaluate", boom)
    r = decide(e, 1, "100")
    assert r.decision.outcome is DecisionOutcome.DENY
    assert r.decision.system_reason is SystemReason.ENGINE_ERROR
    assert e.store.audit_entries()[-1]["kind"] == "engine_error"


def test_storage_failure_denies_and_records_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    e = engine(DAILY)
    real = e.store.insert_action

    def fail(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(e.store, "insert_action", fail)
    r = decide(e, 1, "100")
    assert r.decision.outcome is DecisionOutcome.DENY
    monkeypatch.setattr(e.store, "append_audit", fail)
    r2 = decide(e, 2, "100")
    assert r2.decision.outcome is DecisionOutcome.DENY
    assert r2.status is None
    monkeypatch.setattr(e.store, "insert_action", real)


def test_naive_clock_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone"):
        Context(now=datetime(2026, 1, 1))  # noqa: DTZ001


def test_runtime_currency_mismatch_is_an_engine_error_not_a_comparison() -> None:

    with pytest.raises(CurrencyMismatchError):
        _cmp(BinOp.GT, M(1, "NGN"), M(1, "USD"))


# ---- money semantics ------------------------------------------------------------------------------------------------


def test_conversion_rounds_away_from_zero_and_history_is_not_repriced() -> None:
    fx = """policy p for tool "transfer_funds" {
      deny "limit" when (sum(convert(prev.amount, NGN)) over 24h) + convert(call.amount, NGN) > 3_000 NGN
      allow when true
    }"""
    e = engine(fx, MULTI)
    r1 = Rate(base=asset("USD"), quote=asset("NGN"), value="1500.0001", as_of=T0, max_age=timedelta(days=1))  # type: ignore[arg-type]
    # 0.01 USD at 1500.0001 = 15.000001 NGN -> 15.01 NGN (away from zero, A-001)
    a = e.decide(act(1, "0.01", currency="USD"), ctx(1, rates=(r1,)))
    entry = next(x for x in e.store.audit_entries() if x["kind"] == "decision")["payload"]
    assert entry["conversions"][0]["to"] == "15.01 NGN"
    assert a.decision.outcome is DecisionOutcome.ALLOW
    # the rate collapses; the prior action keeps its stored 15.01 NGN, so 2984.99 NGN more fits exactly
    r2 = Rate(base=asset("USD"), quote=asset("NGN"), value="1", as_of=T0, max_age=timedelta(days=1))  # type: ignore[arg-type]
    assert e.decide(act(2, "2984.99", currency="NGN"), ctx(2, rates=(r2,))).decision.outcome is DecisionOutcome.ALLOW
    assert e.decide(act(3, "0.01", currency="NGN"), ctx(3, rates=(r2,))).decision.outcome is DecisionOutcome.DENY


def test_window_includes_same_instant_and_excludes_exactly_window_old() -> None:
    src = 'policy p for tool "transfer_funds" {\n deny "v" when (count(prev) over 1h) >= 1\n allow when true\n}'
    e = engine(src)
    assert decide(e, 0, "1").decision.outcome is DecisionOutcome.ALLOW
    assert decide(e, 0, "1").decision.outcome is DecisionOutcome.DENY  # same timestamp counts (A-002)
    assert decide(e, 60, "1").decision.outcome is DecisionOutcome.ALLOW  # exactly 1h old: outside (now-w, now]


def test_beneficiary_age_from_registry_only() -> None:
    src = 'policy p for tool "transfer_funds" {\n deny "new" when beneficiary(call.to).age < 24h\n allow when true\n}'
    e = engine(src)
    assert decide(e, 1, "1", to="acct-unregistered").decision.reason == "new"
    # a denied attempt does not start a clock: 25h later the unregistered account is still new
    assert decide(e, 60 * 25, "1", to="acct-unregistered").decision.reason == "new"
    assert decide(e, 60 * 25 + 1, "1").decision.outcome is DecisionOutcome.ALLOW


# ---- audit log ----------------------------------------------------------------------------------------------------


def test_audit_log_masks_personal_data_and_detects_tampering(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'guard.db'}"
    e = engine(DAILY, url=url)
    for i in range(5):
        decide(e, i, "1000", to="0123456789")
    raw = json.dumps(e.store.audit_entries())
    assert "0123456789" not in raw
    assert "****6789" in raw
    assert e.store.verify_audit() == []
    with e.store.engine.begin() as conn:
        conn.execute(text("UPDATE guard_audit SET payload = replace(payload, 'ALLOW', 'DENY') WHERE seq = 3"))
    problems = e.store.verify_audit()
    assert [p.seq for p in problems] == [3]
    assert "does not match" in problems[0].problem


def test_audit_log_detects_deletion_reordering_and_truncation() -> None:
    e = engine(DAILY)
    for i in range(5):
        decide(e, i, "1000")
    anchor = e.store.head()
    with e.store.engine.begin() as conn:
        conn.execute(text("DELETE FROM guard_audit WHERE seq = 2"))
    assert any("sequence gap" in p.problem for p in e.store.verify_audit())

    e2 = engine(DAILY)
    for i in range(5):
        decide(e2, i, "1000")
    anchor = e2.store.head()
    with e2.store.engine.begin() as conn:
        conn.execute(text("DELETE FROM guard_audit WHERE seq = (SELECT max(seq) FROM guard_audit)"))
    assert e2.store.verify_audit() == []  # a shorter chain is internally valid...
    assert e2.store.verify_audit(anchor)  # ...but the exported anchor exposes the truncation


def test_every_decision_is_audited_with_rule_and_policy_version() -> None:
    e = engine(DAILY)
    decide(e, 1, "2000000")
    entry = [x for x in e.store.audit_entries() if x["kind"] == "decision"][-1]["payload"]
    assert entry["outcome"] == "HOLD"
    assert entry["fired"][0]["text"].startswith('require_approval("finance_lead")')
    assert len(entry["policy_version"]) == 64
    assert entry["inputs"]["amount"] == "2000000.00 NGN"
    assert entry["facts"]["user.role"] == "ops"


def test_concurrent_engines_on_one_database_cannot_jointly_exceed_a_limit(tmp_path: Path) -> None:
    """Two Guard instances (separate locks, separate connections) race split payments against one limit."""
    url = f"sqlite:///{tmp_path / 'shared.db'}"
    src = DAILY.replace("require_approval", "// require_approval")
    engines = [engine(src, url=url) for _ in range(2)]
    results: list[GuardResult] = []
    guard = threading.Lock()
    start = threading.Barrier(2)

    def worker(e: GuardEngine, offset: int) -> None:
        start.wait()
        for i in range(15):
            r = e.decide(act(1 + offset * 0.001 + i * 0.01, "1000000"), ctx(1 + offset * 0.001 + i * 0.01))
            with guard:
                results.append(r)

    threads = [threading.Thread(target=worker, args=(e, n)) for n, e in enumerate(engines)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    allowed = [r for r in results if r.decision.outcome is DecisionOutcome.ALLOW]
    assert len(results) == 30
    assert all(r.status is not None for r in results)
    assert len(allowed) == 10  # exactly 10 x 1M fit under the 10M limit, whichever engine decided them
    assert engines[0].store.verify_audit() == []


def test_values_below_a_binding_minimum_are_schema_violations() -> None:
    """D-068: a tool schema's minimum (e.g. amount >= 1 kobo) is enforced before any rule runs."""
    spec = dict(NGN.fields)
    spec["amount"] = dataclasses.replace(spec["amount"], minimum=1)
    floor = Binding(TargetKind.TOOL, TOOL, spec)
    e = engine('policy p for tool "transfer_funds" { allow when true }', floor)
    assert e.decide(act(1, "0.01"), ctx(1)).decision.outcome is DecisionOutcome.ALLOW
    for i, amount in enumerate(("0", "-5"), start=2):
        d = e.decide(act(i, amount), ctx(i)).decision
        assert d.outcome is DecisionOutcome.DENY, amount
        assert d.system_reason is SystemReason.SCHEMA_VIOLATION, amount
    with pytest.raises(ValueError, match="money and int"):
        FieldSpec(FieldKind.STR, minimum=1)
