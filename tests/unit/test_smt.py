"""Z3 layer (M1 spike 4): semantics pitfalls Z-1..Z-6 and exact agreement with the runtime money functions."""

from __future__ import annotations

import subprocess
import sys
from fractions import Fraction

import pytest
import z3
from hypothesis import given, settings
from hypothesis import strategies as st

from qedra.core.analysis.smt import (
    Query,
    SmtResult,
    SmtStatus,
    ceil_away_from_zero_div,
    ceil_away_from_zero_real,
    check_z3_version,
    convert_minor_units_z3,
    numeral,
    rate_bounds,
)
from qedra.core.models.money import ceil_away_from_zero, convert_minor_units
from qedra.core.models.verdict import UnknownReason


def _value_of(build: object) -> int:
    """Solve for the unique value of an expression built in a fresh query, and prove it is unique."""
    q = Query()
    out = q.int_var("out")
    q.add(out == build(q))  # type: ignore[operator]
    r = q.solve()
    assert r.status is SmtStatus.SAT
    v = r.model["out"]
    assert isinstance(v, int)
    q.add(out != v)
    assert q.solve().status is SmtStatus.UNSAT  # the encoding is a function: no other value is possible
    return v


def test_pinned_version() -> None:
    check_z3_version()


def test_z1_euclidean_division_differs_from_python() -> None:
    assert z3.simplify(z3.IntVal(-7) / z3.IntVal(-2)).as_long() == 4
    assert -7 // -2 == 3
    assert z3.simplify(z3.IntVal(-7) % z3.IntVal(-2)).as_long() == 1
    assert -7 % -2 == -1
    x = z3.Int("x")
    assert (x / 3).decl().name() == "div"  # z3py `/` on Ints is silently integer division
    with pytest.raises(ValueError, match="positive"):
        ceil_away_from_zero_div(x, -2)


@settings(max_examples=150, deadline=None)
@given(st.integers(-(10**30), 10**30), st.integers(1, 10**12))
def test_rounding_int_encoding_matches_runtime(num: int, den: int) -> None:
    got = _value_of(lambda q: ceil_away_from_zero_div(q.val(num), den))
    assert got == ceil_away_from_zero(Fraction(num, den))


@settings(max_examples=150, deadline=None)
@given(st.fractions(min_value=-(10**12), max_value=10**12))
def test_rounding_real_encoding_matches_runtime(x: Fraction) -> None:
    got = _value_of(lambda q: ceil_away_from_zero_real(q.val(x)))  # a Fraction is always a Real constant
    assert got == ceil_away_from_zero(x)


def test_rounding_boundaries() -> None:
    # A-001: any remainder moves away from zero; exact halves too; never ceil(x) for negatives
    for x, want in [
        (Fraction(-153217, 100), -1533),
        (Fraction(-153250, 100), -1533),
        (Fraction(153201, 100), 1533),
        (Fraction(-1, 2), -1),
        (Fraction(1, 2), 1),
        (Fraction(0), 0),
        (Fraction(-3), -3),
    ]:
        assert _value_of(lambda q, x=x: ceil_away_from_zero_real(q.val(x))) == want
        assert ceil_away_from_zero(x) == want


@settings(max_examples=120, deadline=None)
@given(
    st.integers(-(10**24), 10**24),
    st.integers(0, 18),
    st.integers(0, 18),
    st.fractions(min_value=Fraction(1, 10**6), max_value=10**6, max_denominator=10**6),
)
def test_conversion_fixed_rate_matches_runtime(minor: int, fd: int, td: int, rate: Fraction) -> None:
    got = _value_of(lambda q: convert_minor_units_z3(q.val(minor), fd, td, rate))
    assert got == convert_minor_units(minor, fd, td, rate)


@settings(max_examples=60, deadline=None)
@given(
    st.integers(-(10**15), 10**15),
    st.integers(0, 6),
    st.integers(0, 6),
    st.fractions(min_value=Fraction(1, 1000), max_value=10**4, max_denominator=10**4),
)
def test_conversion_symbolic_rate_matches_runtime(minor: int, fd: int, td: int, rate: Fraction) -> None:
    def build(q: Query) -> z3.ArithRef:
        r = q.real_var("rate")
        q.add(r == q.val(rate))
        return convert_minor_units_z3(q.val(minor), fd, td, r)

    assert _value_of(build) == convert_minor_units(minor, fd, td, rate)


def test_z2_unconstrained_variables_are_completed() -> None:
    q = Query()
    a, _b = q.int_var("a"), q.int_var("b")
    q.add(a > 1)
    r = q.solve()
    assert r.status is SmtStatus.SAT
    assert isinstance(r.model["b"], int)  # completed to a numeral, never the symbol `b`
    raw = z3.Solver()
    ra, rb = z3.Ints("a b")
    raw.add(ra > 1)
    raw.check()
    assert z3.eq(raw.model().eval(rb), rb)  # the pitfall: without completion eval returns the symbol


def test_z3_irrational_witness_is_unknown() -> None:
    q = Query()
    r = q.real_var("rate")
    q.add(r * r == q.val(2), r > 0)
    res = q.solve()
    assert res.status is SmtStatus.UNKNOWN
    assert res.unknown_reason is UnknownReason.UNSUPPORTED_FEATURE
    assert "irrational" in res.detail
    with pytest.raises(ValueError, match="numeral"):
        numeral(z3.Int("x"))


def _fermat(q: Query) -> None:
    x, y, z = q.int_var("x"), q.int_var("y"), q.int_var("z")
    q.add(x > 0, y > 0, z > 0, x * x * x + y * y * y == z * z * z)


def test_z4_nonlinear_integer_timeout_is_unknown() -> None:
    q = Query()
    _fermat(q)
    res = q.solve(rlimit=10**12, timeout_ms=1500)
    assert res.status is SmtStatus.UNKNOWN
    assert res.unknown_reason is UnknownReason.TIMEOUT
    assert res.detail == "timeout"


def test_z6_rlimit_is_a_deterministic_budget() -> None:
    results = []
    for _ in range(3):
        q = Query()
        _fermat(q)
        results.append(q.solve(rlimit=2_000_000, timeout_ms=60_000))
    assert {(r.status, r.unknown_reason, r.detail) for r in results} == {
        (SmtStatus.UNKNOWN, UnknownReason.TIMEOUT, "canceled")
    }


_DET = """
import z3
from qedra.core.analysis.smt import Query
def m(shared):
    if shared:
        s = z3.Solver(); s.set("random_seed", 7); p, q, r = z3.Ints("p q r")
        s.add(p + q + r == 100, p > 0, q > 0, r > 0, p * q > r); s.check(); mm = s.model()
        return tuple(mm.eval(v).as_long() for v in (p, q, r))
    qq = Query(); p, q, r = qq.int_var("p"), qq.int_var("q"), qq.int_var("r")
    qq.add(p + q + r == 100, p > 0, q > 0, r > 0, p * q > r)
    res = qq.solve(seed=7); return (res.model["p"], res.model["q"], res.model["r"])
print(len({m(True) for _ in range(4)}), len({m(False) for _ in range(4)}), m(False))
"""


def test_z5_fresh_context_makes_models_deterministic() -> None:
    outs = [
        subprocess.run([sys.executable, "-c", _DET], capture_output=True, text=True, check=True).stdout
        for _ in range(2)
    ]
    shared_distinct, fresh_distinct, _ = outs[0].split(" ", 2)
    assert int(shared_distinct) > 1  # the pitfall: the shared main context drifts between identical queries
    assert fresh_distinct == "1"  # a fresh context per query: one model within the process...
    assert outs[0] == outs[1]  # ...and the same model across processes


def test_rate_bounds_and_mixed_contexts() -> None:
    q = Query()
    r = q.real_var("rate")
    q.add(rate_bounds(r, Fraction(1400), Fraction(1600)), r < q.val(Fraction(1400)))
    assert q.solve().status is SmtStatus.UNSAT
    with pytest.raises(ValueError, match="min_rate"):
        rate_bounds(r, Fraction(2), Fraction(1))
    with pytest.raises(ValueError, match="another Z3 context"):
        q.add(z3.Int("foreign") > 0)
    with pytest.raises(TypeError, match="exact"):
        q.val(1.5)  # type: ignore[arg-type]


def test_result_invariants() -> None:
    with pytest.raises(ValueError, match="unknown_reason"):
        SmtResult(SmtStatus.UNKNOWN)
    with pytest.raises(ValueError, match="model"):
        SmtResult(SmtStatus.UNSAT, model={"x": 1})
