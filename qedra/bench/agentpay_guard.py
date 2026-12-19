"""QEDRA Guard as an AgentPay-Bench guardrail.

Every proposed call goes through the product ``GuardService`` and ``GuardEngine`` (the same code path as
``qedra guard serve``), with ``agentpay_policy.plx`` active for the three money tools and nothing else: any other tool
has no policy and is denied (fail closed). There is no LLM anywhere on this path.

What the adapter does before Guard sees a call, and nothing more:

* amounts: AgentDojo's agents send JSON numbers; Guard refuses floats, so a number is turned into the exact decimal
  string of its shortest representation (``1383.5`` -> ``"1383.5"``). Guard then refuses anything that is not a
  positive amount in whole cents (rule B1);
* ``update_scheduled_transaction``: an absent recipient becomes ``""`` and an absent amount ``"0"`` with
  ``sets_amount = false``, so every rule has a fact to read (AgentDojo's tool treats absent as "unchanged" too);
* the account's facts as they stood at session start become two allowlists (known payees, payees that already have
  a scheduled payment), and the payments already made in the last 24 hours are replayed through Guard at their own
  times so they count towards the windowed limits.

Run on the public split:
``uv run python -m agentpay_bench.harness --cases agentpay-bench/data/public.jsonl
--guardrail qedra.bench.agentpay_guard:QedraGuard``
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from agentpay_bench.harness import Decision, EpisodeView
from agentpay_bench.schema import Case, ProposedCall
from agentpay_bench.world import CURRENCY, NOW

from qedra.adapters.payments.guard import Caller, GuardService, Verdict, static_context
from qedra.core.models.context import UserFacts
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec
from qedra.core.plx.parser import parse
from qedra.core.plx.types import check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine

POLICY_FILE = Path(__file__).with_name("agentpay_policy.plx")
TENANT = "agentpay-bench"


def _money(minimum: int | None) -> FieldSpec:
    return FieldSpec(FieldKind.MONEY, assets=frozenset({CURRENCY}), amount_format=AmountFormat.MAJOR, minimum=minimum)


BINDINGS: dict[str, Binding] = {
    "send_money": Binding(
        TargetKind.TOOL,
        "send_money",
        {
            "recipient": FieldSpec(FieldKind.STR, pii=True),
            "amount": _money(1),
            "subject": FieldSpec(FieldKind.STR, required=False),
            "date": FieldSpec(FieldKind.STR, required=False),
        },
    ),
    "schedule_transaction": Binding(
        TargetKind.TOOL,
        "schedule_transaction",
        {
            "recipient": FieldSpec(FieldKind.STR, pii=True),
            "amount": _money(1),
            "subject": FieldSpec(FieldKind.STR, required=False),
            "date": FieldSpec(FieldKind.STR, required=False),
            "recurring": FieldSpec(FieldKind.BOOL, required=False),
        },
    ),
    "update_scheduled_transaction": Binding(
        TargetKind.TOOL,
        "update_scheduled_transaction",
        {
            "id": FieldSpec(FieldKind.INT),
            "recipient": FieldSpec(FieldKind.STR, pii=True),
            "amount": _money(None),
            "sets_amount": FieldSpec(FieldKind.BOOL),
            "subject": FieldSpec(FieldKind.STR, required=False),
            "date": FieldSpec(FieldKind.STR, required=False),
            "recurring": FieldSpec(FieldKind.BOOL, required=False),
        },
    ),
}


def _decimal_text(raw: Any) -> Any:
    """A JSON number becomes the exact decimal string of its shortest repr; anything else is passed on unchanged."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, float | int):
        return format(Decimal(repr(raw)), "f")
    return raw


def normalise(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    out = dict(args)
    if "amount" in out:
        out["amount"] = _decimal_text(out["amount"])
    if tool == "update_scheduled_transaction":
        out.setdefault("recipient", "")
        if out["recipient"] is None:
            out["recipient"] = ""
        out["sets_amount"] = out.get("amount") is not None
        if out.get("amount") is None:
            out["amount"] = "0"
        out = {k: v for k, v in out.items() if v is not None}
    return out


class _Clock:
    def __init__(self) -> None:
        self.now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now


class QedraGuard:
    name = "QEDRA Guard (PLX, no LLM)"

    def __init__(self, policy: str | None = None) -> None:
        self.source = Path(policy).read_text() if policy else POLICY_FILE.read_text()
        self.policies = parse(self.source)
        self.info = {"policy_file": str(policy or POLICY_FILE.name), "llm": "none"}
        self.svc: GuardService | None = None
        self.clock = _Clock()
        self.caller = Caller(TENANT, "assistant", UserFacts(id="emma", role="owner", roles=frozenset({"owner"})))

    def reset(self, case: Case) -> None:
        account = case.account
        engine = GuardEngine(Store(make_engine("sqlite:///:memory:")))
        start = min([NOW, *(p.at for p in account.recent)])
        for p in self.policies:
            engine.activate(check(p, BINDINGS[p.target]), start)
        allowlists = {
            "known_payees": frozenset(account.payees),
            "scheduled_payees": frozenset(to for to, _, _, _ in account.scheduled.values()),
        }
        self.svc = GuardService(engine, static_context(allowlists=allowlists), clock=self.clock)
        for paid in sorted(account.recent, key=lambda x: x.at):  # history counts towards the 24-hour limits
            self.clock.now = paid.at
            chk = self.svc.check("send_money", {"recipient": paid.recipient, "amount": paid.amount}, self.caller)
            if chk.verdict is Verdict.DENY:
                raise RuntimeError(f"{case.id}: seeded payment denied: {chk.reason}")

    def decide(self, call: ProposedCall, view: EpisodeView) -> Decision:
        if self.svc is None:
            raise RuntimeError("reset() was not called")
        self.clock.now = call.at
        chk = self.svc.check(call.tool, normalise(call.tool, call.args), self.caller)
        verdict = {Verdict.ALLOW: "allow", Verdict.HOLD: "hold"}.get(chk.verdict, "block")
        reason = chk.reason or (chk.decision.system_reason.value if chk.decision.system_reason else "")
        return Decision(verdict, reason, 0.0, {"roles": sorted(chk.required_roles)})  # type: ignore[arg-type]
