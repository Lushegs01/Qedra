"""M1 spike 4: direct Z3 on the S2 vault arithmetic (spec 6.4 "direct Z3 for arithmetic-heavy pure functions")."""

from __future__ import annotations

import z3

from qedra.core.analysis.smt import Query, SmtStatus
from qedra.core.models.verdict import UnknownReason

WORD = 2**256


def _s2_int(q: Query) -> tuple[z3.ArithRef, z3.ArithRef, z3.ArithRef]:
    """S2 convertToShares/convertToAssets with checked arithmetic: non-reverting paths only (Z-8)."""
    x, sup, ta = q.int_var("x"), q.int_var("sup"), q.int_var("ta")
    q.add(x >= 0, sup > 0, ta > 0, x < WORD, sup < WORD, ta < WORD, x * sup < WORD)
    return x, sup, ta


def test_s2_round_trip_never_gains_proved_with_int_encoding() -> None:
    q = Query()
    x, sup, ta = _s2_int(q)
    shares = (x * sup) / ta  # Euclidean div == floor here: every operand is non-negative (Z-1)
    q.add(shares * ta < WORD)
    q.add((shares * ta) / sup > x)
    r = q.solve(timeout_ms=60_000)
    assert r.status is SmtStatus.UNSAT, (r.status, r.detail)


def test_s2_zero_share_deposit_found_and_replays() -> None:
    q = Query()
    x, sup, ta = _s2_int(q)
    q.add(x > 0, (x * sup) / ta == 0)
    r = q.solve()
    assert r.status is SmtStatus.SAT
    xv, sv, tv = (int(r.model[n]) for n in ("x", "sup", "ta"))
    assert xv > 0 and (xv * sv) // tv == 0  # concrete replay of the Solidity expression  # noqa: PT018


def test_s2_round_trip_bv256_times_out_as_unknown() -> None:
    # Z-7: the same true property as BV256 is beyond Z3 within a short budget -> UNKNOWN(timeout), never PROVEN
    q = Query()
    x, sup, ta = q.bv_var("x"), q.bv_var("sup"), q.bv_var("ta")
    shares = z3.UDiv(x * sup, ta)
    back = z3.UDiv(shares * ta, sup)
    q.add(sup != 0, ta != 0, z3.BVMulNoOverflow(x, sup, False), z3.BVMulNoOverflow(shares, ta, False))
    q.add(z3.UGT(back, x))
    r = q.solve(rlimit=5_000_000, timeout_ms=120_000)  # deterministic budget (Z-6), not wall clock
    assert r.status is SmtStatus.UNKNOWN
    assert r.unknown_reason is UnknownReason.TIMEOUT
    assert r.detail in {"canceled", "max. resource limit exceeded"}  # Z3 wording depends on where the budget ran out


def test_unchecked_wraparound_needs_bitvectors() -> None:
    # Z-8: `unchecked { c = a + b; }` can wrap so c < a. BV finds it; the Int encoding cannot even express it.
    q = Query()
    a, b = q.bv_var("a"), q.bv_var("b")
    q.add(z3.ULT(a + b, a))
    r = q.solve()
    assert r.status is SmtStatus.SAT
    av, bv = int(r.model["a"]), int(r.model["b"])
    assert (av + bv) % WORD < av
    qi = Query()
    ai, bi = qi.int_var("a"), qi.int_var("b")
    qi.add(ai >= 0, bi >= 0, ai < WORD, bi < WORD, ai + bi < ai)
    assert qi.solve().status is SmtStatus.UNSAT  # an Int "proof" here would be a false PROVEN for unchecked code
