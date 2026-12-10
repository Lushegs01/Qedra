"""Window cache and aggregate optimisations (M3 latency work): they must never change a decision.

* Equality indexes and the frameless fast path give exactly the result of a plain linear scan (hypothesis).
* The per-engine window cache stays coherent with the database: approvals, rejections and expiries made by another
  Guard instance on the same database are seen, and a "now" further back than the cache holds forces a reload.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from qedra.bench.latency import measure
from qedra.core.models.context import Context
from qedra.core.models.verdict import DecisionOutcome
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.evaluator import CompiledPolicy, Window
from qedra.core.runtime.record import M, Rec
from qedra.core.runtime.store import Status, Store, make_engine
from tests.unit.test_guard_engine import BEN, LEAD, OPS, T0, act, ctx

US = 1_000_000
BINDING = Binding(
    TargetKind.TOOL,
    "transfer_funds",
    {
        "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN"}), amount_format=AmountFormat.MINOR),
        "to": FieldSpec(FieldKind.STR),
        "memo": FieldSpec(FieldKind.STR, required=False),
        "n": FieldSpec(FieldKind.INT),
    },
)
CONDITIONS = [
    "(sum(prev.amount) over 1h where prev.to == call.to) + call.amount > 3000 NGN",  # indexed on `to`
    "(sum(prev.amount) over 1h where call.to == prev.to and prev.n > 2) + call.amount > 2000 NGN",  # indexed, flipped
    '(count(prev) over 1h where prev.actor == call.actor and prev.memo == "x") > 2',  # indexed; memo may be absent
    "(sum(prev.amount) over 1h where prev.memo == call.memo) > 1000 NGN",  # optional field: never indexed
    '(count(prev) over 30m where prev.memo == "x" and prev.to == call.to) > 1',  # first conjunct may raise: no index
    "(sum(prev.amount) over 1h) + call.amount > 5000 NGN",  # fast path
    "(count(prev) over 10m) > 3",  # fast path, count
    "(max(prev.amount) over 1h where prev.to == call.to or prev.n == call.n) > 900 NGN",  # `or`: no index
    '(count(prev) over 1h where prev.to == "b") > 1',  # literal key
    "(count(prev) over 1h where prev.n == call.n) > 1",  # int key
]

recs = st.builds(
    lambda i, t, actor, to, memo, n, amt: Rec(
        f"p{i}",
        t,
        actor,
        "transfer_funds",
        {"amount": M(amt, "NGN"), "to": to, "n": n, **({} if memo is None else {"memo": memo})},
    ),
    st.integers(0, 10**9),
    st.integers(-2 * 3600 * US, 60 * US),  # some outside every window, some stamped after `now`
    st.sampled_from(["a1", "a2", "a3"]),
    st.sampled_from(["a", "b", "c"]),
    st.sampled_from([None, "x", "y"]),
    st.integers(0, 4),
    st.integers(0, 1500),
)


@settings(max_examples=300, deadline=None)
@given(
    st.sampled_from(CONDITIONS),
    st.lists(recs, max_size=25, unique_by=lambda r: r.id),
    st.sampled_from(["a1", "a2"]),
    st.sampled_from(["a", "b", "z"]),
    st.sampled_from([None, "x"]),
    st.integers(0, 4),
    st.integers(0, 1500),
)
def test_optimised_aggregates_equal_a_linear_scan(  # noqa: PLR0917 - hypothesis arguments
    cond: str, history: list[Rec], actor: str, to: str, memo: str | None, n: int, amount: int
) -> None:
    cp = check(
        parse_one(f'policy p for tool "transfer_funds" {{\n deny "x" when {cond}\n allow when true\n}}'), BINDING
    )
    fields = {"amount": M(amount, "NGN"), "to": to, "n": n, **({} if memo is None else {"memo": memo})}
    call = Rec("c", 0, actor, "transfer_funds", fields)
    c = Context(now=datetime(1970, 1, 1, tzinfo=UTC))
    fast = CompiledPolicy.of(cp).evaluate(call, Window(history), c)
    slow = CompiledPolicy.of(cp, optimise=False).evaluate(call, list(history), c)
    assert [r.index for r in fast.denies] == [r.index for r in slow.denies]
    assert [(r.index, why) for r, why, _ in fast.unknown] == [(r.index, why) for r, why, _ in slow.unknown]


def test_window_index_tracks_puts_drops_and_prunes() -> None:
    r1 = Rec("1", 10, "a", "t", {"to": "x"})
    r2 = Rec("2", 20, "a", "t", {"to": "y"})
    w = Window([r1])
    buckets, _ = w.index("to")
    w.put(r2)
    assert set(buckets) == {"x", "y"}
    w.put(Rec("1", 30, "a", "t", {"to": "y"}))  # same action, changed (e.g. released later)
    assert set(buckets) == {"y"}
    assert sorted(r.id for r in buckets["y"].values()) == ["1", "2"]
    w.prune(25)
    assert [r.id for r in w] == ["1"]
    assert set(buckets["y"]) == {"1"}


# ---- cache coherence across Guard instances -------------------------------------------------------------------

LIMIT = """
policy payouts for tool "transfer_funds" {
  deny "daily limit" when (sum(prev.amount) over 24h) + call.amount > 5_000_000 NGN
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
"""


def _engines(url: str) -> tuple[GuardEngine, GuardEngine]:
    from tests.unit.test_guard_engine import NGN  # noqa: PLC0415 - shared binding, imported where used

    out = []
    for _ in range(2):
        e = GuardEngine(Store(make_engine(url)))
        e.activate(check(parse_one(LIMIT), NGN), T0)
        out.append(e)
    return out[0], out[1]


def test_window_cache_sees_another_instances_approvals_and_rejections(tmp_path: object) -> None:
    a, b = _engines(f"sqlite:///{tmp_path}/shared.db")
    assert a.decide(act(1, "1000000"), ctx(1)).decision.outcome is DecisionOutcome.ALLOW  # A caches 1M
    held = act(2, "2000000")
    assert b.decide(held, ctx(2)).decision.outcome is DecisionOutcome.HOLD  # held by B: counts (3M)
    other = act(3, "1500000")
    assert b.decide(other, ctx(3)).decision.outcome is DecisionOutcome.HOLD  # 4.5M counted
    # A must see both of B's holds: 4.5M + 1M breaks 5M
    assert a.decide(act(4, "1000000"), ctx(4)).decision.reason == "daily limit"
    # B rejects one hold: A must stop counting it (3M + 1M fits)
    b.reject("t1", other.id, LEAD, ctx(5, LEAD))
    assert a.decide(act(6, "1000000"), ctx(6)).decision.outcome is DecisionOutcome.ALLOW  # now 4M
    # B approves the other: still counted (now from its release time); 4M + 1.5M breaks 5M
    assert b.approve("t1", held.id, LEAD, ctx(7, LEAD)).status is Status.ALLOWED
    assert a.decide(act(8, "1500000"), ctx(8)).decision.reason == "daily limit"
    assert a.decide(act(9, "900000"), ctx(9)).decision.outcome is DecisionOutcome.ALLOW


def test_window_cache_reloads_when_asked_further_back_than_it_holds() -> None:
    a, _ = _engines("sqlite:///:memory:")  # (separate in-memory databases: only `a` is used)
    for i in range(4):
        assert a.decide(act(i, "1000000"), ctx(i)).decision.outcome is DecisionOutcome.ALLOW
    # jump a day and a half ahead: the cache prunes everything before it
    late = 36 * 60
    assert a.decide(act(late, "1000000"), ctx(late)).decision.outcome is DecisionOutcome.ALLOW
    # then a decision stamped back inside the first window: the 4M must be visible again (reload, not cache)
    back = 10 * 60
    assert a.decide(act(back, "1500000"), ctx(back)).decision.reason == "daily limit"


def test_expiry_by_another_instance_stops_counting(tmp_path: object) -> None:
    a, b = _engines(f"sqlite:///{tmp_path}/shared.db")
    held = act(1, "4000000")
    assert a.decide(held, ctx(1)).decision.outcome is DecisionOutcome.HOLD
    assert a.decide(act(2, "1500000"), ctx(2)).decision.reason == "daily limit"
    assert b.expire("t1", T0 + timedelta(hours=25)) == 1
    assert a.decide(act(3, "1500000"), ctx(3, OPS)).decision.outcome is DecisionOutcome.HOLD  # 1.5M > 1M: approval


def test_latency_benchmark_runs_and_reports_a_sane_mix() -> None:
    """Regression guard only: the M3 gate number comes from `python -m qedra.bench.latency` (PROGRESS.md)."""
    r = measure(decisions=400, history=200)
    assert r.decisions == 400
    assert sum(r.outcomes.values()) == 400
    assert r.outcomes.get("ALLOW", 0) > 300
    assert 0 < r.p50_ms <= r.p99_ms <= r.max_ms
    assert r.p99_ms < 50  # loose: CI machines vary; the gate measurement is separate


_ = BEN  # the shared fixtures above register beneficiaries used by act()/ctx()
