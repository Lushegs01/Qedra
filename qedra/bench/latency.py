"""Off-chain Guard decision latency (M3 gate: p99 < 5 ms).

Measures ``GuardEngine.decide`` end to end on a file-backed SQLite database (WAL, synchronous=FULL, BEGIN IMMEDIATE),
with the Section 5.2 payout policy active and a realistic 24h window already populated, so every decision reads its
history, evaluates a windowed aggregate, writes the action and appends a hash-chained audit entry.

Run: ``python -m qedra.bench.latency [--decisions N] [--history H] [--db PATH]``.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from qedra.core.models.action import Action, ActionKind, Actor, ActorKind, ToolTarget
from qedra.core.models.context import BeneficiaryRecord, Context, UserFacts
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine

POLICY = """
policy payouts for tool "transfer_funds" {
  deny "over hard cap" when call.amount > 5_000_000 NGN
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 10_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
"""
BINDING = Binding(
    TargetKind.TOOL,
    "transfer_funds",
    {
        "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN"}), amount_format=AmountFormat.MAJOR),
        "to": FieldSpec(FieldKind.STR, pii=True),
    },
)
T0 = datetime(2026, 12, 10, tzinfo=UTC)
ACTORS = 20
BENEFICIARIES = [f"{i:010d}" for i in range(50)]


@dataclass(frozen=True)
class LatencyReport:
    decisions: int
    history_in_window: int
    p50_ms: float
    p90_ms: float
    p99_ms: float
    max_ms: float
    mean_ms: float
    outcomes: dict[str, int]
    database: str
    python: str
    machine: str


def _action(i: int, minutes: float, amount: int) -> Action:
    return Action(
        id=f"lat-{i}",
        kind=ActionKind.TOOL_CALL,
        tenant="bench",
        actor=Actor(id=f"agent-{i % ACTORS}", kind=ActorKind.AGENT),
        target=ToolTarget(tool="transfer_funds"),
        arguments={"amount": str(amount), "to": BENEFICIARIES[i % len(BENEFICIARIES)]},
        timestamp=T0 + timedelta(minutes=minutes),
        idempotency_key=f"k-{i}",
    )


def measure(decisions: int = 5000, history: int = 1000, db: Path | None = None) -> LatencyReport:
    tmp = None
    if db is None:
        tmp = tempfile.TemporaryDirectory()
        db = Path(tmp.name) / "guard.db"
    try:
        e = GuardEngine(Store(make_engine(f"sqlite:///{db}")))
        e.activate(check(parse_one(POLICY), BINDING), T0)
        old = T0 - timedelta(days=30)
        ben = {b: BeneficiaryRecord(id=b, first_seen=old, verification_tier=2, country="NG") for b in BENEFICIARIES}
        user = UserFacts(id="u-ops", role="ops", roles=frozenset({"ops"}))
        span = 60.0 * 20  # all actions within 20 hours: every one stays inside the 24h window
        total = history + decisions
        step = span / total
        outcomes: dict[str, int] = {}
        times: list[float] = []
        for i in range(total):
            minutes = i * step
            amount = 1_000 + (i * 7919) % 50_000 if i % 97 else 1_500_000  # mostly allow; every 97th is held (> 1M)
            a = _action(i, minutes, amount)
            c = Context(now=a.timestamp, beneficiaries=ben, user=user)
            t = time.perf_counter_ns()
            r = e.decide(a, c)
            dt = (time.perf_counter_ns() - t) / 1e6
            if i >= history:
                times.append(dt)
                outcomes[r.decision.outcome.value] = outcomes.get(r.decision.outcome.value, 0) + 1
        q = statistics.quantiles(times, n=100, method="inclusive")
        return LatencyReport(
            decisions=decisions,
            history_in_window=history,
            p50_ms=round(q[49], 3),
            p90_ms=round(q[89], 3),
            p99_ms=round(q[98], 3),
            max_ms=round(max(times), 3),
            mean_ms=round(statistics.fmean(times), 3),
            outcomes=outcomes,
            database="sqlite file, WAL, synchronous=FULL",
            python=platform.python_version(),
            machine=f"{platform.machine()} {platform.processor() or ''}".strip(),
        )
    finally:
        if tmp is not None:
            tmp.cleanup()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--decisions", type=int, default=5000)
    ap.add_argument("--history", type=int, default=1000)
    ap.add_argument("--db", type=Path)
    a = ap.parse_args()
    print(json.dumps(asdict(measure(a.decisions, a.history, a.db)), indent=2))


if __name__ == "__main__":
    main()
