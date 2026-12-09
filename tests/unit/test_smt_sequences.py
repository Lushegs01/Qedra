"""M1 spike 4: bounded-sequence aggregates and rate loopholes in Z3, each witness replayed concretely.

The policies are hand-encoded here (PLX compilation is M4) and replayed through a tiny test-only reference
evaluator (the real runtime engine is M3). What this pins: Z3 finds the loopholes, proves their absence within k,
returns exact witnesses, and agrees with the runtime money functions to the minor unit.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

import pytest
import z3

from qedra.core.analysis.smt import Query, SmtStatus, convert_minor_units_z3, rate_bounds
from qedra.core.models.money import convert_minor_units

DAY = 86_400
CAP = 1_000_000_00  # kobo: per-call hard cap 1,000,000 NGN
PER_BENEFICIARY = 1_500_000_00
GOAL = 3_000_000_00  # "no actor moves more than 3,000,000 NGN per 24h"


@dataclass(frozen=True)
class Act:
    t: int
    to: int
    amount: int


def _window(prior: list[Act], now: int, *, include_now: bool) -> list[Act]:
    return [p for p in prior if now - DAY < p.t and (p.t <= now if include_now else p.t < now)]


def ref_allows(seq: list[Act], *, per_actor: bool, include_now: bool) -> bool:
    """Reference: decide each action in order; prior = earlier-decided actions (all allowed here)."""
    for i, a in enumerate(seq):
        if a.amount <= 0 or a.amount > CAP:
            return False
        w = _window(seq[:i], a.t, include_now=include_now)
        if not per_actor:
            w = [p for p in w if p.to == a.to]
        if sum(p.amount for p in w) + a.amount > (GOAL if per_actor else PER_BENEFICIARY):
            return False
    return True


def ref_goal_broken(seq: list[Act]) -> bool:
    return any(sum(p.amount for p in seq[: i + 1] if a.t - DAY < p.t <= a.t) > GOAL for i, a in enumerate(seq))


def encode(k: int, *, per_actor: bool, include_now: bool) -> tuple[Query, list[tuple[z3.ArithRef, ...]]]:
    """k actions by one actor, decided in order, all allowed by the policy, and the goal broken."""
    q = Query()
    acts = [(q.int_var(f"t{i}"), q.int_var(f"to{i}"), q.int_var(f"a{i}")) for i in range(k)]
    zero = q.val(0)
    for i, (t, to, a) in enumerate(acts):
        q.add(a > 0, a <= CAP, to >= 0, to < k)
        if i:
            q.add(t >= acts[i - 1][0])  # decision order; equal timestamps allowed (same clock tick)
        in_w = []
        for tp, top, ap in acts[:i]:
            cond = z3.And(t - DAY < tp, tp <= t if include_now else tp < t)
            if not per_actor:
                cond = z3.And(cond, top == to)
            in_w.append(z3.If(cond, ap, zero))
        q.add(z3.Sum([*in_w, a]) <= (GOAL if per_actor else PER_BENEFICIARY))
    broken = [
        z3.Sum([z3.If(z3.And(t - DAY < tp, tp <= t), ap, zero) for tp, _, ap in acts[: i + 1]]) > GOAL
        for i, (t, _, _) in enumerate(acts)
    ]
    q.add(z3.Or(*broken))
    return q, acts


def _replay(model: dict[str, int | Fraction], k: int) -> list[Act]:
    return [Act(int(model[f"t{i}"]), int(model[f"to{i}"]), int(model[f"a{i}"])) for i in range(k)]


def test_split_payment_loophole_found_and_replays() -> None:
    q, _ = encode(4, per_actor=False, include_now=True)
    r = q.solve()
    assert r.status is SmtStatus.SAT
    seq = _replay(dict(r.model), 4)
    assert ref_allows(seq, per_actor=False, include_now=True)  # every call allowed by the naive policy...
    assert ref_goal_broken(seq)  # ...and together they break the goal
    assert len({a.to for a in seq}) > 1  # by splitting across beneficiaries


@pytest.mark.parametrize("k", [4, 8, 12])
def test_fixed_policy_no_loophole_within_k(k: int) -> None:
    q, _ = encode(k, per_actor=True, include_now=True)
    r = q.solve()
    assert r.status is SmtStatus.UNSAT, (r.status, r.detail)  # "no loophole within k actions", nothing more
    assert r.elapsed_s < 30


def test_open_window_reading_has_same_timestamp_loophole() -> None:
    # Spec 5.2 says the window is (now - window, now). Read literally, an earlier-decided action with the SAME
    # timestamp is outside every later window, so equal-timestamp splits dodge even the fixed per-actor limit.
    q, _ = encode(4, per_actor=True, include_now=False)
    r = q.solve()
    assert r.status is SmtStatus.SAT
    seq = _replay(dict(r.model), 4)
    assert ref_allows(seq, per_actor=True, include_now=False)
    assert ref_goal_broken(seq)
    assert any(seq[i].t == seq[j].t for i in range(4) for j in range(i))
    assert not ref_allows(seq, per_actor=True, include_now=True)  # the inclusive reading blocks it


def test_rate_loophole_round_trips_to_the_minor_unit() -> None:
    # Rule: deny when convert(call.amount, NGN) > 1,000,000 NGN. Goal: no single payment above 700 USD.
    # Owner bounds the USD->NGN rate in [1400, 1600]. Below 1000000/700 ~ 1428.57 the rule lets > 700 USD through.
    q = Query()
    cents, rate, ngn = q.int_var("cents"), q.real_var("rate"), q.int_var("kobo")
    q.add(rate_bounds(rate, Fraction(1400), Fraction(1600)))
    q.add(ngn == convert_minor_units_z3(cents, 2, 2, rate))
    q.add(ngn <= CAP, cents > 700_00)
    r = q.solve()
    assert r.status is SmtStatus.SAT, r.detail
    c, rt, k = r.model["cents"], r.model["rate"], r.model["kobo"]
    assert isinstance(c, int)
    assert isinstance(k, int)
    assert Fraction(1400) <= Fraction(rt) < Fraction(1_000_000, 700)  # the enabling rate is reported
    assert convert_minor_units(c, 2, 2, Fraction(rt)) == k  # identical amount to the minor unit
    assert k <= CAP


def test_rate_loophole_absent_when_bounds_exclude_it() -> None:
    q = Query()
    cents, rate = q.int_var("cents"), q.real_var("rate")
    q.add(rate_bounds(rate, Fraction(1500), Fraction(1600)))
    q.add(convert_minor_units_z3(cents, 2, 2, rate) <= CAP, cents > 700_00)
    r = q.solve()
    assert r.status is SmtStatus.UNSAT, r.detail


def encode_count_limited(k: int, max_prior: int) -> Query:
    """Per-beneficiary 1.5M limit plus at most ``max_prior`` earlier calls in the 24h window (inclusive reading)."""
    q = Query()
    acts = [(q.int_var(f"t{i}"), q.int_var(f"to{i}"), q.int_var(f"a{i}")) for i in range(k)]
    zero, one = q.val(0), q.val(1)
    for i, (t, to, a) in enumerate(acts):
        q.add(a > 0, a <= CAP, to >= 0, to < k)
        if i:
            q.add(t >= acts[i - 1][0])
        in_w = [z3.And(t - DAY < tp, tp <= t) for tp, _, _ in acts[:i]]
        same = [z3.If(z3.And(c, top == to), ap, zero) for c, (_, top, ap) in zip(in_w, acts[:i], strict=True)]
        q.add(z3.Sum([*same, a]) <= PER_BENEFICIARY)
        q.add(z3.Sum([*[z3.If(c, one, zero) for c in in_w], zero]) <= max_prior)
    q.add(
        z3.Or(
            *[
                z3.Sum([z3.If(z3.And(t - DAY < tp, tp <= t), ap, zero) for tp, _, ap in acts[: i + 1]]) > GOAL
                for i, (t, _, _) in enumerate(acts)
            ]
        )
    )
    return q


@pytest.mark.parametrize("k", [8, 16, 24])
def test_count_limit_closes_split_loophole_within_k(k: int) -> None:
    # at most 3 calls of <= 1M per 24h: 3M is not > 3M, so no loophole; needs reasoning over counts AND amounts
    r = encode_count_limited(k, max_prior=2).solve()
    assert r.status is SmtStatus.UNSAT, (r.status, r.detail)
    assert r.elapsed_s < 30


def test_count_limit_too_loose_is_found_and_replays() -> None:
    k = 8
    r = encode_count_limited(k, max_prior=3).solve()
    assert r.status is SmtStatus.SAT
    seq = _replay(dict(r.model), k)
    assert ref_goal_broken(seq)
    for i, a in enumerate(seq):  # replay the count-limited policy concretely
        w = _window(seq[:i], a.t, include_now=True)
        assert len(w) <= 3
        assert sum(p.amount for p in w if p.to == a.to) + a.amount <= PER_BENEFICIARY
        assert 0 < a.amount <= CAP
