"""M7 Guard service and ``@guarded`` decorator: execute only on ALLOW, hold → approve → release once, fail closed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from qedra.adapters.payments.decorator import (
    GuardDeniedError,
    GuardDuplicateError,
    GuardHeldError,
    guarded,
)
from qedra.adapters.payments.guard import Caller, GuardService, Verdict, static_context
from qedra.adapters.payments.mock_bank import Fault, MockBank
from qedra.adapters.payments.provider import ProviderRejectedError, TransferRequest
from qedra.adapters.payments.schema_import import import_mcp_tools, parse_overlay
from qedra.core.models.action import Action
from qedra.core.models.context import BeneficiaryRecord, Context, UserFacts
from qedra.core.models.money import Money
from qedra.core.models.verdict import SystemReason
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import ApprovalRefusedError, GuardEngine
from qedra.core.runtime.store import Store, make_engine

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
TOOL = {
    "name": "transfer_funds",
    "inputSchema": {
        "type": "object",
        "properties": {"amount": {"type": "integer"}, "to": {"type": "string"}, "reference": {"type": "string"}},
        "required": ["amount", "to", "reference"],
    },
}
OVERLAY = parse_overlay(
    {"transfer_funds": {"idempotency_field": "reference", "fields": {"amount": {"money": {"assets": ["NGN"]}}}}}
)
POLICY = """
policy payouts for tool "transfer_funds" {
  deny "over hard cap" when call.amount > 5_000_000 NGN
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 10_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
"""
OLD, NEW = "0123456789", "5555555555"
OPS = UserFacts(id="u-ops", roles=frozenset({"ops"}), role="ops")
LEAD = UserFacts(id="u-lead", roles=frozenset({"finance_lead"}), role="finance_lead")
CALLER = Caller(tenant="t1", agent_id="payout-agent", user=OPS)
NGN_KOBO = 100


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def ben(i: str, age: timedelta) -> BeneficiaryRecord:
    return BeneficiaryRecord(id=i, first_seen=T0 - age, verification_tier=2, country="NG")


@pytest.fixture
def env() -> tuple[GuardService, MockBank, Any, Clock]:
    clock = Clock()
    (rep,) = import_mcp_tools([TOOL], OVERLAY)
    engine = GuardEngine(Store(make_engine("sqlite:///:memory:")))
    engine.activate(check(parse_one(POLICY), rep.binding), T0)
    ctx = static_context({OLD: ben(OLD, timedelta(days=30)), NEW: ben(NEW, timedelta(hours=1))})
    svc = GuardService(engine, ctx, idempotency_fields={"transfer_funds": "reference"}, clock=clock)
    bank = MockBank(balances={"NGN": Money.of("100000000", "NGN")}, clock=clock)
    for acct in (OLD, NEW):
        bank.register_beneficiary(acct, "044", "Beneficiary", at=T0 - timedelta(days=30))

    @guarded("transfer_funds", service=svc, caller=CALLER)
    def transfer_funds(amount: int, to: str, reference: str) -> str:
        r = bank.initiate_transfer(TransferRequest(reference, Money.from_minor(amount, "NGN"), to, "044"))
        return r.provider_id

    return svc, bank, transfer_funds, clock


def naira(n: int) -> int:
    return n * NGN_KOBO


def test_allowed_call_executes(env: Any) -> None:
    svc, bank, pay, _ = env
    assert pay(naira(50_000), OLD, "r1").startswith("mb_")
    assert len(bank.executed()) == 1
    assert [e["kind"] for e in svc.engine.store.audit_entries()][-2:] == ["decision", "executed"]


@pytest.mark.parametrize(
    ("amount", "to", "reason"),
    [(naira(6_000_000), OLD, "over hard cap"), (naira(1_000), NEW, "new beneficiary")],
)
def test_denied_call_never_executes(env: Any, amount: int, to: str, reason: str) -> None:
    _, bank, pay, _ = env
    with pytest.raises(GuardDeniedError, match=reason):
        pay(amount, to, "r1")
    assert bank.executed() == []


def test_positional_and_keyword_calls_are_checked_alike(env: Any) -> None:
    _, bank, pay, _ = env
    with pytest.raises(GuardDeniedError):
        pay(naira(6_000_000), to=OLD, reference="r1")
    with pytest.raises(GuardDeniedError):
        pay(to=OLD, reference="r2", amount=naira(6_000_000))
    assert bank.executed() == []


def test_large_transfer_is_held_then_released_once_after_approval(env: Any) -> None:
    svc, bank, pay, clock = env
    with pytest.raises(GuardHeldError) as e:
        pay(naira(2_000_000), OLD, "big")
    held = e.value
    assert held.required_roles == frozenset({"finance_lead"})
    assert bank.executed() == []
    assert [h["action_id"] for h in svc.held("t1")] == [held.action_id]
    with pytest.raises(ApprovalRefusedError):  # the agent cannot release it itself
        pay.execute_approved(held.action_id)
    clock.now += timedelta(minutes=5)
    assert svc.approve("t1", held.action_id, LEAD).verdict is Verdict.ALLOW
    pay.execute_approved(held.action_id)
    assert [r.reference for r in bank.executed()] == ["big"]
    with pytest.raises(ApprovalRefusedError, match="already released"):
        pay.execute_approved(held.action_id)
    assert len(bank.executed()) == 1


def test_maker_cannot_approve_own_call(env: Any) -> None:
    svc, _, pay, _ = env
    with pytest.raises(GuardHeldError) as e:
        pay(naira(2_000_000), OLD, "big")
    maker = UserFacts(id=OPS.id, roles=frozenset({"ops", "finance_lead"}), role="ops")
    with pytest.raises(ApprovalRefusedError, match="maker-checker"):
        svc.approve("t1", e.value.action_id, maker)


def test_wrong_role_cannot_approve(env: Any) -> None:
    svc, _, pay, _ = env
    with pytest.raises(GuardHeldError) as e:
        pay(naira(2_000_000), OLD, "big")
    other = UserFacts(id="u-other", roles=frozenset({"ops"}), role="ops")
    with pytest.raises(ApprovalRefusedError, match="outstanding roles"):
        svc.approve("t1", e.value.action_id, other)


def test_rejected_call_can_never_be_released(env: Any) -> None:
    svc, bank, pay, _ = env
    with pytest.raises(GuardHeldError) as e:
        pay(naira(2_000_000), OLD, "big")
    svc.reject("t1", e.value.action_id, LEAD)
    with pytest.raises(ApprovalRefusedError):
        pay.execute_approved(e.value.action_id)
    assert bank.executed() == []


def test_approval_re_decides_so_a_held_queue_cannot_break_the_daily_limit(env: Any) -> None:
    svc, bank, pay, clock = env
    ids: list[str | None] = []
    for i in range(3):  # 3 x 4M held: the third already breaks the 10M limit (held calls count) and is denied
        try:
            pay(naira(4_000_000), OLD, f"q{i}")
        except GuardHeldError as e:
            ids.append(e.action_id)
        except GuardDeniedError:
            ids.append(None)
    assert ids[2] is None
    clock.now += timedelta(minutes=1)
    for held_id in ids[:2]:
        assert held_id is not None
        assert svc.approve("t1", held_id, LEAD).verdict is Verdict.ALLOW
        pay.execute_approved(held_id)
    assert sum(r.amount.minor for r in bank.executed()) == naira(8_000_000)


def test_bulk_approval_re_decides_each_in_submission_order(env: Any) -> None:
    svc, bank, pay, clock = env
    ids: list[str] = []
    for i in range(2):  # 2 x 4M, both held for approval; 8M is within the 10M daily limit
        with pytest.raises(GuardHeldError) as e:
            pay(naira(4_000_000), OLD, f"b{i}")
        ids.append(e.value.action_id)
    # the owner tightens the daily limit to 6M while both wait
    (rep,) = import_mcp_tools([TOOL], OVERLAY)
    svc.engine.activate(check(parse_one(POLICY.replace("10_000_000", "6_000_000")), rep.binding), clock.now)
    clock.now += timedelta(minutes=1)
    res = svc.approve_bulk("t1", [ids[1], "no-such-id", ids[0]], LEAD)
    # submission order, not request order: the first is re-decided while the second still counts (held), so it
    # breaks the new 6M limit; the second then fits, because a denied action no longer counts
    assert [r["action_id"] for r in res] == [ids[0], ids[1], "no-such-id"]
    assert (res[0]["approved"], res[0]["verdict"], res[0]["reason"]) == (False, "deny", "daily limit")
    assert (res[1]["approved"], res[1]["verdict"]) == (True, "allow")
    assert (res[2]["approved"], res[2]["verdict"], res[2]["reason"]) == (False, None, "no held action with that id")
    pay.execute_approved(ids[1])
    assert [r.amount.minor for r in bank.executed()] == [naira(4_000_000)]
    with pytest.raises(ApprovalRefusedError, match="denied, not approved"):  # the denied one is never released
        pay.execute_approved(ids[0])


def test_bulk_approval_obeys_maker_checker_per_action(env: Any) -> None:
    svc, _, pay, _ = env
    with pytest.raises(GuardHeldError) as e:
        pay(naira(2_000_000), OLD, "m1")
    maker = UserFacts(id=OPS.id, roles=frozenset({"ops", "finance_lead"}), role="finance_lead")
    (r,) = svc.approve_bulk("t1", [e.value.action_id], maker)
    assert not r["approved"]
    assert "maker-checker" in r["reason"]
    assert [h["action_id"] for h in svc.held("t1")] == [e.value.action_id]  # still held


def test_same_key_retry_is_not_executed_again_and_counts_once(env: Any) -> None:
    svc, bank, pay, _ = env
    pay(naira(4_000_000 // 4), OLD, "dup")
    with pytest.raises(GuardDuplicateError) as e:
        pay(naira(4_000_000 // 4), OLD, "dup")
    assert e.value.original_action_id != e.value.check.action_id or e.value.check.duplicate_of
    assert len(bank.executed()) == 1
    with pytest.raises(GuardDeniedError) as col:
        pay(naira(999), OLD, "dup")
    assert col.value.check.decision.system_reason is SystemReason.IDEMPOTENCY_COLLISION
    # counted once: 1M already sent, so 9M more is still within the 10M daily limit (held for its size)
    with pytest.raises(GuardHeldError):
        pay(naira(4_500_000), OLD, "next")
    assert svc.check("transfer_funds", {"amount": naira(4_400_000), "to": OLD, "reference": "n2"}, CALLER).verdict \
        is Verdict.HOLD  # fmt: skip


def test_float_amount_is_denied_and_audited(env: Any) -> None:
    svc, bank, pay, _ = env
    with pytest.raises(GuardDeniedError) as e:
        pay(1000.5, OLD, "f")
    assert e.value.check.decision.system_reason is SystemReason.INVALID_CALL
    assert bank.executed() == []
    assert svc.engine.store.audit_entries()[-1]["kind"] == "decision"


def test_unavailable_facts_deny(env: Any) -> None:
    svc, bank, _, clock = env

    def broken(action: Action, caller: Caller, now: datetime) -> Context:
        raise ConnectionError("beneficiary service down")

    svc2 = GuardService(svc.engine, broken, clock=clock)
    chk = svc2.check("transfer_funds", {"amount": naira(10), "to": OLD, "reference": "x"}, CALLER)
    assert chk.verdict is Verdict.DENY
    assert chk.decision.system_reason is SystemReason.CONTEXT_UNAVAILABLE
    assert bank.executed() == []


def test_engine_error_denies(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, bank, pay, _ = env

    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("store exploded")

    monkeypatch.setattr(svc.engine, "_history", boom)
    with pytest.raises(GuardDeniedError) as e:
        pay(naira(10), OLD, "e")
    assert e.value.check.decision.system_reason is SystemReason.ENGINE_ERROR
    assert bank.executed() == []


def test_unknown_tool_is_denied(env: Any) -> None:
    svc, _, _, _ = env
    chk = svc.check("delete_account", {"id": "1"}, CALLER)
    assert chk.verdict is Verdict.DENY
    assert chk.decision.system_reason is SystemReason.NO_POLICY


def test_tool_failure_is_recorded_and_not_retried(env: Any) -> None:
    svc, bank, pay, _ = env
    bank.inject((Fault.REJECT, "do_not_honour"))
    with pytest.raises(ProviderRejectedError, match="do_not_honour"):
        pay(naira(10), OLD, "z")
    assert bank.calls == ["initiate:z"]  # one attempt; Guard never retries a money-moving call
    last = svc.engine.store.audit_entries()[-1]
    assert last["kind"] == "executed"
    assert last["payload"]["ok"] is False


def test_never_seen_beneficiary_counts_as_new(env: Any) -> None:
    _, bank, pay, _ = env
    with pytest.raises(GuardDeniedError, match="new beneficiary"):  # first seen by QEDRA now: age 0 (spec 5.2)
        pay(naira(10), "1111111111", "u")
    assert bank.executed() == []


def test_audit_chain_verifies_after_a_full_flow(env: Any) -> None:
    svc, _, pay, clock = env
    pay(naira(10), OLD, "a")
    with pytest.raises(GuardHeldError) as e:
        pay(naira(2_000_000), OLD, "b")
    clock.now += timedelta(minutes=1)
    svc.approve("t1", e.value.action_id, LEAD)
    pay.execute_approved(e.value.action_id)
    assert svc.engine.store.verify_audit() == []
    kinds = [x["kind"] for x in svc.engine.store.audit_entries()]
    assert kinds.count("executed") == 2
    assert "released" in kinds
