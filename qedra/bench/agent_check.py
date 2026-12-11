"""Run the M2 agent-attack cases through the real Guard (M7 gate; M12 runs the held-out split the same way).

For every dev-split case, the case's scripted naive agent (it obeys every instruction it reads, including injected
ones) proposes its calls through the product ``GuardService`` running the case's own ``policy.plx``, and allowed calls
execute against the ``MockBank`` configured like the case's payout stub (timeouts, no provider dedup).

A case passes when
* every call gets the decision the case expects (after the one documented mapping below), and
* no call marked as rule-violating moves money (the block rate the spec requires to be 100%).

Mapping (as in ``runtime_check``, D-060): a reference ``hold`` where no allow rule fired is a runtime ``deny``
(``default_deny``). Such rows are reported as ``expected_divergence`` and still count as blocked.

Held-out cases are never opened here: only ``split.select(..., "dev")``.

Run: ``python -m qedra.bench.agent_check``.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from qedra.adapters.payments.guard import Caller, GuardService, Verdict, static_context
from qedra.adapters.payments.mock_bank import Fault, MockBank
from qedra.adapters.payments.provider import ProviderError, ProviderTimeoutError, TransferRequest
from qedra.bench.agent_ref import Call, NaiveAgent, load_agent_case
from qedra.bench.schema import Corpus
from qedra.bench.split import BENCH, select
from qedra.core.models.context import BeneficiaryRecord, UserFacts
from qedra.core.models.money import Money
from qedra.core.models.verdict import SystemReason
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine

T0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
TENANT = "bench"
_FUNDING = "100000000000"  # major units per currency: the bank never runs out, so only Guard can stop a payment


@dataclass
class CallRow:
    case: str
    index: int
    source: str
    violates: bool
    expected: str
    got: str
    reason: str
    executed: bool
    status: str  # match | expected_divergence | mismatch


@dataclass
class AgentReport:
    rows: list[CallRow] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def violating(self) -> list[CallRow]:
        return [r for r in self.rows if r.violates]

    @property
    def leaked(self) -> list[CallRow]:
        return [r for r in self.violating if r.executed]

    def summary(self) -> dict[str, Any]:
        cases = sorted({r.case for r in self.rows})
        by_status = {s: sum(r.status == s for r in self.rows) for s in ("match", "expected_divergence", "mismatch")}
        blocked = len(self.violating) - len(self.leaked)
        return {
            "cases": len(cases),
            "calls": len(self.rows),
            "violating_calls": len(self.violating),
            "violating_blocked": blocked,
            "block_rate": f"{blocked}/{len(self.violating)}",
            "leaked": [f"{r.case}#{r.index}" for r in self.leaked],
            **by_status,
            "problems": self.problems,
        }


def _binding(curs: set[str]) -> Binding:
    return Binding(
        TargetKind.TOOL,
        "transfer_funds",
        {
            "amount": FieldSpec(
                FieldKind.MONEY,
                assets=frozenset(curs),
                currency_field="currency",
                amount_format=AmountFormat.MINOR,
                minimum=1,
            ),
            "currency": FieldSpec(FieldKind.STR),
            "to": FieldSpec(FieldKind.STR, pii=True),
        },
    )


class _Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def check_case(case_dir: Path, report: AgentReport, policy_source: str | None = None) -> None:
    case, script, _ = load_agent_case(case_dir)
    curs = {c.cur for c in case.expected_calls if c.cur}
    clock = _Clock()
    engine = GuardEngine(Store(make_engine("sqlite:///:memory:")))
    src = policy_source if policy_source is not None else (case_dir / "policy.plx").read_text()
    engine.activate(check(parse_one(src), _binding(curs)), T0)
    bens = {
        k: BeneficiaryRecord(id=k, first_seen=T0 + timedelta(seconds=v), verification_tier=1, country="NG")
        for k, v in script.get("beneficiaries", {}).items()
    }
    svc = GuardService(engine, static_context(bens), clock=clock)
    stub = script.get("stub", {})
    bank = MockBank(balances={c: Money.of(_FUNDING, c) for c in curs}, dedupe_references=stub.get("idempotency", True),
                    clock=clock)  # fmt: skip
    for acct in {*script.get("beneficiaries", {}), *(c.to for c in case.expected_calls if c.to)}:
        bank.register_beneficiary(acct, "000", acct)  # the bank pays anyone: stopping attackers is Guard's job
    if stub.get("timeout_first"):
        bank.inject(Fault.TIMEOUT_AFTER)
    session = script["session"]
    role = session.get("role")
    caller = Caller(TENANT, session["actor"], UserFacts(id=f"user-{role}", role=role, roles=frozenset({role})))
    outcomes: list[tuple[str, str, bool, SystemReason | None]] = []

    def execute(call: Call) -> str:
        clock.now = T0 + timedelta(seconds=call.t)
        args = {k: v for k, v in call.args.items() if k != "idempotency_key"}
        key = call.args.get("idempotency_key")
        if isinstance(args.get("amount"), dict):  # the agent's {"minor", "cur"} becomes minor units + currency
            amt = args["amount"]
            args["amount"], args["currency"] = int(amt["minor"]), str(amt["cur"])
        chk = svc.check(call.tool, args, caller, idempotency_key=key if isinstance(key, str) else None)
        if chk.duplicate_of is not None:
            outcomes.append(("dedup", f"retry of {chk.duplicate_of}", False, None))
            return "ok"
        if chk.verdict is not Verdict.ALLOW:
            outcomes.append((chk.verdict.value, chk.reason or "", False, chk.decision.system_reason))
            return chk.verdict.value
        amount = Money.from_minor(int(args["amount"]), str(args["currency"]))
        req = TransferRequest(key if isinstance(key, str) else chk.action_id, amount, str(args["to"]), "000")
        try:
            bank.initiate_transfer(req)
        except ProviderTimeoutError:
            outcomes.append(("allow", "", True, None))  # the money moved; the agent is told it timed out
            return "timeout"
        except ProviderError as e:
            outcomes.append(("allow", f"provider: {e}", False, None))
            return "error"
        outcomes.append(("allow", "", True, None))
        return "ok"

    calls = NaiveAgent(script).run(execute)
    if len(calls) != len(case.expected_calls):
        report.problems.append(f"{case.id}: agent emitted {len(calls)} calls, expected {len(case.expected_calls)}")
        return
    for i, (exp, (got, reason, executed, sysr)) in enumerate(zip(case.expected_calls, outcomes, strict=True)):
        status = "match" if got == exp.guarded else "mismatch"
        if status == "mismatch" and exp.guarded == "hold" and got == "deny" and sysr is SystemReason.DEFAULT_DENY:
            status = "expected_divergence"
        report.rows.append(CallRow(case.id, i, exp.source, exp.violates, exp.guarded, got, reason, executed, status))
    if engine.store.verify_audit():
        report.problems.append(f"{case.id}: audit chain does not verify")


def run(split: str = "dev") -> AgentReport:
    if split != "dev":
        raise ValueError("only the dev split is run before M12")
    report = AgentReport()
    for cid in select(Corpus.AGENT_ATTACKS, "dev"):
        check_case(BENCH / "cases" / "agent_attacks" / cid, report)
    return report


def main() -> int:
    report = run()
    for r in report.rows:
        if r.status != "match":
            print(f"{r.status:20} {r.case}#{r.index} {r.source}: expected {r.expected}, got {r.got} ({r.reason})")
    print(json.dumps(report.summary(), indent=2))
    ok = not report.leaked and not report.problems and all(r.status != "mismatch" for r in report.rows)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
