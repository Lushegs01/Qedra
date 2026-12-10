"""Thin Z3 layer: one fresh context per query, deterministic budgets, honest results, exact money encodings.

Facts established in the M1 spike (spikes/toolchain-z3.md, docs/TOOLCHAIN_LIMITS.md Z-1..Z-9):

* **Z-1** SMT-LIB integer ``div``/``mod`` are Euclidean, Python's ``//``/``%`` are floored; they differ for negative
  divisors (``-7 div -2 = 4``, ``-7 // -2 = 3``). z3py's ``/`` on two Ints silently means ``div``. Encoders here only
  ever divide by a *positive Python int*, where both agree, and never use ``/`` on Int terms otherwise.
* **Z-2** ``model.eval(x)`` returns the symbol ``x`` itself for a variable the model does not constrain. We always
  evaluate with ``model_completion=True`` and refuse any value that is not a numeral.
* **Z-3** Nonlinear real arithmetic can return *irrational* (algebraic) witnesses, e.g. ``r*r == 2``. A money witness
  must be exact, so an algebraic value turns the result into UNKNOWN rather than being approximated.
* **Z-4** Nonlinear integer arithmetic is undecidable; Z3 returns ``unknown``. A wall-clock ``timeout`` reports
  reason ``"timeout"``; an ``rlimit`` budget reports ``"canceled"`` or ``"max. resource limit exceeded"`` depending
  on where it ran out. Both map to UNKNOWN(timeout), never to "no
  loophole".
* **Z-5** Models depend on the history of Z3's shared main context within a process (same query, same seed, three
  different models). Each :class:`Query` owns a fresh ``z3.Context``, which made models identical across runs.
* **Z-6** Wall-clock timeouts depend on machine load (and overshoot: a 20 s timeout returned after 23 s);
  ``rlimit`` is a deterministic work budget. ``rlimit`` is the primary budget, the timeout only a safety net.
* **Z-7** Nonlinear 256-bit bitvector arithmetic (mul/div, as in the S2 vault) finds bugs but rarely proves: the true
  S2 round-trip property timed out as BV256 and was proved in 0.05 s as Int with explicit ``< 2**256`` bounds.
* **Z-8** The Int encoding is sound only for *checked* arithmetic (Solidity >= 0.8 outside ``unchecked``), where an
  overflow reverts and the bounds describe exactly the non-reverting paths. For ``unchecked``/assembly code wrap-around
  is the semantics and only BV is sound. The choice is recorded as a ``Scope`` assumption (M5).
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction

import z3

from qedra.core.models.verdict import UnknownReason

Z3_VERSION = "5.5.0.0"
DEFAULT_RLIMIT = 50_000_000
DEFAULT_TIMEOUT_MS = 60_000

Numeral = int | Fraction


class SmtStatus(StrEnum):
    SAT = "sat"
    UNSAT = "unsat"
    UNKNOWN = "unknown"


class NonRationalWitnessError(ValueError):
    """The solver produced a witness that is not an exact rational (Z-3)."""


@dataclass(frozen=True)
class SmtResult:
    status: SmtStatus
    model: Mapping[str, Numeral] = field(default_factory=dict)
    unknown_reason: UnknownReason | None = None
    detail: str = ""
    elapsed_s: float = 0.0
    seed: int = 0
    rlimit: int = 0

    def __post_init__(self) -> None:
        if (self.status is SmtStatus.UNKNOWN) != (self.unknown_reason is not None):
            raise ValueError("unknown_reason is required for UNKNOWN and forbidden otherwise")
        if self.model and self.status is not SmtStatus.SAT:
            raise ValueError("only SAT results carry a model")


def check_z3_version() -> None:
    if z3.get_full_version() != Z3_VERSION:
        raise RuntimeError(f"z3 {z3.get_full_version()} is not the pinned {Z3_VERSION}")


def numeral(value: z3.ExprRef) -> Numeral:
    """Convert a model value to an exact Python number; refuses symbols and irrational values (Z-2, Z-3).

    Booleans read as 1 / 0.
    """
    if z3.is_true(value):
        return 1
    if z3.is_false(value):
        return 0
    if z3.is_int_value(value):
        return int(value.as_long())
    if z3.is_bv_value(value):
        return int(value.as_long())  # unsigned reading of the word
    if z3.is_rational_value(value):
        return Fraction(value.numerator_as_long(), value.denominator_as_long())
    if z3.is_algebraic_value(value):
        raise NonRationalWitnessError(f"irrational witness {value}")
    raise NonRationalWitnessError(f"not a numeral: {value}")


def _unknown_reason(raw: str) -> UnknownReason:
    if raw in ("timeout", "canceled", "max. resource limit exceeded", "resource limits reached"):
        return UnknownReason.TIMEOUT
    return UnknownReason.UNSUPPORTED_FEATURE  # e.g. "(incomplete (theory arithmetic))", "smt tactic failed"


class Query:
    """One satisfiability query in its own Z3 context (Z-5)."""

    def __init__(self) -> None:
        self.ctx = z3.Context()
        self._vars: dict[str, z3.ExprRef] = {}
        self._watched: dict[str, z3.ExprRef] = {}
        self._assertions: list[z3.BoolRef] = []

    def int_var(self, name: str) -> z3.ArithRef:
        return self._declare(name, z3.Int(name, self.ctx))

    def real_var(self, name: str) -> z3.ArithRef:
        return self._declare(name, z3.Real(name, self.ctx))

    def bool_var(self, name: str) -> z3.BoolRef:
        """A boolean; its model value is reported as 1 (true) or 0 (false)."""
        return self._declare(name, z3.Bool(name, self.ctx))

    def watch(self, name: str, term: z3.ExprRef) -> None:
        """Report ``term``'s value in a SAT model under ``name`` (e.g. a decision, a converted amount)."""
        if name in self._vars or name in self._watched:
            raise ValueError(f"{name} already declared or watched")
        if term.ctx != self.ctx:
            raise ValueError("term belongs to another Z3 context")
        self._watched[name] = term

    def bv_var(self, name: str, bits: int = 256) -> z3.BitVecRef:
        """An EVM word. Needed for ``unchecked``/assembly arithmetic, where wrap-around is the semantics (Z-8)."""
        return self._declare(name, z3.BitVec(name, bits, self.ctx))

    def _declare(self, name: str, v: z3.ExprRef) -> z3.ExprRef:
        if name in self._vars:
            raise ValueError(f"variable {name} declared twice")
        self._vars[name] = v
        return v

    def val(self, n: Numeral) -> z3.ArithRef:
        """A constant in this query's context (exact; Fraction -> Real, int -> Int)."""
        if isinstance(n, bool) or not isinstance(n, int | Fraction):
            raise TypeError(f"exact int or Fraction required, got {type(n).__name__}")
        if isinstance(n, Fraction):
            return z3.Q(n.numerator, n.denominator, self.ctx)
        return z3.IntVal(n, self.ctx)

    def add(self, *constraints: z3.BoolRef) -> None:
        for c in constraints:
            if c.ctx != self.ctx:
                raise ValueError("constraint belongs to another Z3 context")
            self._assertions.append(c)

    def solve(self, *, rlimit: int = DEFAULT_RLIMIT, timeout_ms: int = DEFAULT_TIMEOUT_MS, seed: int = 0) -> SmtResult:
        s = z3.Solver(ctx=self.ctx)
        s.set("rlimit", rlimit)
        s.set("timeout", timeout_ms)
        s.set("random_seed", seed)
        s.add(*self._assertions)
        start = time.perf_counter()

        def unknown(reason: UnknownReason, detail: str) -> SmtResult:
            return SmtResult(
                SmtStatus.UNKNOWN,
                unknown_reason=reason,
                detail=detail,
                elapsed_s=time.perf_counter() - start,
                seed=seed,
                rlimit=rlimit,
            )

        try:
            r = s.check()
        except z3.Z3Exception as e:
            return unknown(UnknownReason.TOOL_ERROR, str(e))
        if r == z3.unsat:
            return SmtResult(SmtStatus.UNSAT, elapsed_s=time.perf_counter() - start, seed=seed, rlimit=rlimit)
        if r == z3.unknown:
            raw = str(s.reason_unknown())
            return unknown(_unknown_reason(raw), raw)
        m = s.model()
        try:
            values = {n: numeral(m.eval(v, model_completion=True)) for n, v in {**self._vars, **self._watched}.items()}
        except NonRationalWitnessError as e:
            return unknown(UnknownReason.UNSUPPORTED_FEATURE, str(e))
        return SmtResult(SmtStatus.SAT, model=values, elapsed_s=time.perf_counter() - start, seed=seed, rlimit=rlimit)


# --- money encodings: must match qedra.core.models.money exactly (A-001) ---------------------------------------------


def ceil_away_from_zero_div(num: z3.ArithRef, den: int) -> z3.ArithRef:
    """``sign(num/den) * ceil(|num/den|)`` for an Int term and a positive Python int ``den`` (Z-1 safe)."""
    if isinstance(den, bool) or not isinstance(den, int) or den <= 0:
        raise ValueError("den must be a positive int")
    d = z3.IntVal(den, num.ctx)
    return z3.If(num >= 0, (num + d - 1) / d, -((-num + d - 1) / d))


def ceil_away_from_zero_real(x: z3.ArithRef) -> z3.ArithRef:
    """``sign(x) * ceil(|x|)`` for a Real term; ``ToInt`` is floor, so ceil(x) = -floor(-x)."""
    return z3.If(x >= 0, -z3.ToInt(-x), z3.ToInt(x))


def convert_minor_units_z3(
    minor: z3.ArithRef, from_decimals: int, to_decimals: int, rate: Fraction | z3.ArithRef
) -> z3.ArithRef:
    """Z3 twin of :func:`qedra.core.models.money.convert_minor_units`.

    A fixed ``Fraction`` rate gives a linear integer encoding; a symbolic Real rate (bounded by the caller with
    :func:`rate_bounds`) gives a nonlinear one when ``minor`` is also symbolic (Z-4: may be UNKNOWN).
    """
    if isinstance(rate, Fraction):
        if rate <= 0:
            raise ValueError("rate must be positive")
        num = minor * (10**to_decimals * rate.numerator)
        return ceil_away_from_zero_div(num, 10**from_decimals * rate.denominator)
    exact = z3.ToReal(minor) * rate * z3.RealVal(10**to_decimals, minor.ctx) / z3.RealVal(10**from_decimals, minor.ctx)
    return ceil_away_from_zero_real(exact)


def rate_bounds(rate: z3.ArithRef, lo: Fraction, hi: Fraction) -> z3.BoolRef:
    """Owner-declared ``min_rate <= rate <= max_rate`` (spec 5.2), exact."""
    if not (0 < lo <= hi):
        raise ValueError("need 0 < min_rate <= max_rate")
    c = rate.ctx
    return z3.And(rate >= z3.Q(lo.numerator, lo.denominator, c), rate <= z3.Q(hi.numerator, hi.denominator, c))
