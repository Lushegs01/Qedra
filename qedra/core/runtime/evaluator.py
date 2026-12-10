"""Deterministic PLX evaluation (spec 5.2). No LLM, no I/O: the engine hands in the record, the history and the facts.

A checked policy is compiled once into closures. Evaluating a rule returns True/False, or raises ``Unknown`` when a
fact it needs is missing or stale (missing beneficiary tier, missing or stale rate, no stored conversion for a prior
action, no simulated post-state). Any other exception is an engine error, which the engine turns into DENY.

Semantics fixed here (docs/PLX.md Section 4):
* ``and``/``or`` evaluate left to right and short-circuit; the type checker's currency guards rely on it.
* An aggregate sees the prior actions the engine passes (same tenant and tool, ALLOWED or HELD, decided before this
  one) with decision time ``t > now - window`` (A-002; a prior action stamped after ``now`` by clock skew still
  counts, D-061), filtered by ``where``. An empty ``sum``/``max``
  is zero of its static currency.
* ``convert(x, C)`` of the current action converts at the context rate, rounding away from zero (A-001); of
  ``prev.f`` it uses the conversion stored when that action was decided (history is never re-priced).
* ``beneficiary(x).age`` is measured from the registry record's ``first_seen``; an id without a record has age 0
  (D-058). Its ``tier`` and ``country`` need a record.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from qedra.core.models.context import Context, MissingFactError
from qedra.core.models.money import ConversionRecord, CurrencyMismatchError, Money, StaleRateError, asset
from qedra.core.models.money import convert_with_record as _convert
from qedra.core.models.verdict import UnknownReason
from qedra.core.plx.ast import (
    AggKind,
    Aggregate,
    Attr,
    Binary,
    BinOp,
    BoolLit,
    DurationLit,
    Expr,
    FuncCall,
    IntLit,
    ListLit,
    MethodCall,
    MoneyLit,
    Name,
    Neg,
    Not,
    Rule,
    StrLit,
)
from qedra.core.plx.binding import FieldKind
from qedra.core.plx.types import CheckedPolicy
from qedra.core.runtime.record import M, Rec, to_us

US = 1_000_000


class Unknown(Exception):  # noqa: N818 - an outcome, not a bug
    def __init__(self, reason: UnknownReason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class Window:
    """The prior actions an aggregate may see, with lazily built equality indexes.

    An index on field ``F`` maps each value of ``prev.F`` to the actions holding it. It only narrows which actions an
    aggregate visits; the full ``where`` is still evaluated on every visited action, and the index is used only when it
    provably gives the same result as a linear scan (see ``_Compiler.aggregate``). Actions missing ``F`` are kept apart
    so that their presence forces the linear scan (which raises the same UNKNOWN it always would).
    """

    __slots__ = ("_idx", "_recs")

    def __init__(self, recs: Iterable[Rec] = ()) -> None:
        self._recs: dict[str, Rec] = {r.id: r for r in recs}
        self._idx: dict[str, tuple[dict[Any, dict[str, Rec]], dict[str, Rec]]] = {}

    def __iter__(self) -> Iterator[Rec]:
        return iter(self._recs.values())

    def __len__(self) -> int:
        return len(self._recs)

    @staticmethod
    def _key(r: Rec, name: str) -> Any:
        return r.actor if name == "actor" else r.fields.get(name, _ABSENT)

    def put(self, r: Rec) -> None:
        self.drop(r.id)
        self._recs[r.id] = r
        for name, (buckets, missing) in self._idx.items():
            k = self._key(r, name)
            (missing if k is _ABSENT else buckets.setdefault(k, {}))[r.id] = r

    def drop(self, rid: str) -> None:
        r = self._recs.pop(rid, None)
        if r is None:
            return
        for name, (buckets, missing) in self._idx.items():
            k = self._key(r, name)
            if k is _ABSENT:
                missing.pop(rid, None)
            else:
                b = buckets.get(k)
                if b is not None:
                    b.pop(rid, None)
                    if not b:
                        del buckets[k]

    def prune(self, horizon_us: int) -> None:
        """Forget actions at or before ``horizon_us`` (no aggregate window reaches them any more)."""
        for rid in [rid for rid, r in self._recs.items() if r.t_us <= horizon_us]:
            self.drop(rid)

    def without(self, rid: str) -> Window:
        return Window(r for r in self._recs.values() if r.id != rid)

    def index(self, name: str) -> tuple[dict[Any, dict[str, Rec]], dict[str, Rec]]:
        got = self._idx.get(name)
        if got is None:
            buckets: dict[Any, dict[str, Rec]] = {}
            missing: dict[str, Rec] = {}
            for r in self._recs.values():
                k = self._key(r, name)
                (missing if k is _ABSENT else buckets.setdefault(k, {}))[r.id] = r
            got = self._idx[name] = (buckets, missing)
        return got


_ABSENT = object()


def _direct_values(recs: Iterable[Rec], lim: int, name: str | None) -> list[Any]:
    """``count(prev)`` (name None) or ``prev.<name>`` for every action after ``lim``: no ``where``, no frame."""
    if name is None:
        return [1 for p in recs if p.t_us > lim]
    out: list[Any] = []
    for p in recs:
        if p.t_us > lim:
            v = p.fields.get(name, _ABSENT)
            if v is _ABSENT:
                raise Unknown(UnknownReason.MISSING_FACT, f"prev.{name} is absent (optional argument)")
            out.append(v)
    return out


def _tally(kind: AggKind, cur: str | None, values: list[Any]) -> Any:
    if kind is AggKind.COUNT:
        return len(values)
    if cur is not None:
        for v in values:
            if not isinstance(v, M) or v.cur != cur:  # pragma: no cover - guaranteed by the checker
                raise CurrencyMismatchError(f"aggregate over {cur} met {v!r}")
        ms = [v.minor for v in values]
        return M(sum(ms) if kind is AggKind.SUM else max(ms, default=0), cur)
    return sum(values) if kind is AggKind.SUM else max(values, default=0)


@dataclass
class Frame:
    call: Rec
    history: Window
    ctx: Context
    prev: Rec | None = None
    conversions: list[ConversionRecord] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)  # facts read, for the audit record

    @property
    def now_us(self) -> int:
        return self.call.t_us


type Fn = Callable[[Frame], Any]


@dataclass(frozen=True, slots=True)
class Evaluation:
    denies: tuple[Rule, ...]
    approvals: tuple[Rule, ...]
    allows: tuple[Rule, ...]
    unknown: tuple[tuple[Rule, UnknownReason, str], ...]
    conversions: tuple[ConversionRecord, ...]
    facts: dict[str, Any]


def _fact(f: Callable[[], Any]) -> Any:
    try:
        return f()
    except StaleRateError as e:
        raise Unknown(UnknownReason.STALE_RATE, str(e)) from None
    except MissingFactError as e:
        raise Unknown(UnknownReason.MISSING_FACT, str(e)) from None


def _same(a: M, b: M) -> None:
    if a.cur != b.cur:  # the type checker prevents this; reaching it is an engine error, never a silent compare
        raise CurrencyMismatchError(f"{a.cur} vs {b.cur}")


def _cmp(op: BinOp, a: Any, b: Any) -> bool:
    if isinstance(a, M) or isinstance(b, M):
        if not (isinstance(a, M) and isinstance(b, M)):
            raise CurrencyMismatchError(f"cannot compare {a!r} with {b!r}")
        _same(a, b)
        a, b = a.minor, b.minor
    match op:
        case BinOp.EQ:
            return bool(a == b)
        case BinOp.NE:
            return bool(a != b)
        case BinOp.LT:
            return bool(a < b)
        case BinOp.LE:
            return bool(a <= b)
        case BinOp.GT:
            return bool(a > b)
        case BinOp.GE:
            return bool(a >= b)
    raise AssertionError(op)  # pragma: no cover


class _Compiler:
    def __init__(self, cp: CheckedPolicy, *, optimise: bool = True) -> None:
        self.cp = cp
        self.optimise = optimise  # equality indexes and the frameless fast path; off only to test equivalence

    def compile(self, e: Expr) -> Fn:  # noqa: PLR0911
        match e:
            case BoolLit() | IntLit() | StrLit():
                v = e.value
                return lambda _f: v
            case DurationLit():
                us = e.seconds * US
                return lambda _f: us
            case MoneyLit():
                m = self.cp.money_literals[(e.span.line, e.span.column)]
                mv = M(m.minor, m.asset.code)
                return lambda _f: mv
            case ListLit():
                items = [self.compile(i) for i in e.items]
                return lambda f: [i(f) for i in items]
            case Name():
                return self.name(e)
            case Attr():
                return self.attr(e)
            case FuncCall():
                return self.func(e)
            case MethodCall():
                arg = e.args[0]
                name = arg.value if isinstance(arg, StrLit) else ""
                return lambda f: _fact(lambda: f.ctx.require_chain().invariant(name))
            case Aggregate():
                return self.aggregate(e)
            case Not():
                inner = self.compile(e.operand)
                return lambda f: not inner(f)
            case Neg():
                inner = self.compile(e.operand)

                def neg(f: Frame) -> Any:
                    v = inner(f)
                    return M(-v.minor, v.cur) if isinstance(v, M) else -v

                return neg
            case Binary():
                return self.binary(e)
        raise AssertionError(f"cannot compile {e!r}")  # pragma: no cover

    def name(self, e: Name) -> Fn:
        if e.id == "kyc_tier":
            return lambda f: _fact(lambda: f.ctx.require_user().kyc_tier)
        root = e.id
        return lambda _f: root  # roots are resolved by attribute access

    def attr(self, e: Attr) -> Fn:
        obj = e.obj
        n = e.name
        if isinstance(obj, FuncCall) and obj.func == "beneficiary":
            return self.beneficiary_attr(obj, n)
        if not isinstance(obj, Name):  # pragma: no cover - the checker only admits the forms above
            raise AssertionError(f"unexpected attribute base {obj!r}")
        root = obj.id
        if root in {"call", "prev"}:
            return self.action_field(root, n)
        if root == "agent":
            return lambda f: f.call.actor
        if root == "user":
            return self.user_field(n)
        if root == "tx":
            return lambda f: f.call.tx[n]
        raise AssertionError(f"unexpected root {root}")  # pragma: no cover

    def action_field(self, root: str, n: str) -> Fn:
        def get(f: Frame) -> Any:
            r = f.call if root == "call" else f.prev
            if r is None:  # pragma: no cover - the checker keeps prev inside aggregates
                raise AssertionError("prev outside an aggregate")
            if n == "actor":
                return r.actor
            try:
                return r.fields[n]
            except KeyError:
                raise Unknown(UnknownReason.MISSING_FACT, f"{root}.{n} is absent (optional argument)") from None

        return get

    def user_field(self, n: str) -> Fn:
        def get(f: Frame) -> Any:
            u = _fact(f.ctx.require_user)
            if n == "role":
                if u.role is None:
                    raise Unknown(UnknownReason.MISSING_FACT, "the session has no active role")
                f.facts["user.role"] = u.role
                return u.role
            return u.id if n == "id" else u.kyc_tier

        return get

    def beneficiary_attr(self, call: FuncCall, n: str) -> Fn:
        idf = self.compile(call.args[0])

        def get(f: Frame) -> Any:
            bid = idf(f)
            rec = f.ctx.beneficiaries.get(bid)
            if n == "age":
                age = 0 if rec is None else max(0, f.now_us - to_us(rec.first_seen))
                f.facts.setdefault("beneficiary_age_s", {})[bid] = age // US
                return age
            if rec is None:
                raise Unknown(UnknownReason.MISSING_FACT, f"beneficiary has no registry record (needed: {n})")
            return rec.verification_tier if n == "tier" else rec.country

        return get

    def func(self, e: FuncCall) -> Fn:
        if e.func == "allowlist":
            arg = e.args[0]
            name = arg.value if isinstance(arg, StrLit) else ""
            return lambda f: _fact(lambda: f.ctx.allowlist(name))
        if e.func == "balance_change":
            arg = e.args[0]
            acct = arg.id if isinstance(arg, Name) else ""

            def bal(f: Frame) -> M:
                m: Money = _fact(lambda: f.ctx.require_chain().balance_change(acct))
                return M(m.minor, m.asset.code)

            return bal
        if e.func == "convert":
            return self.convert(e)
        raise AssertionError(f"unexpected function {e.func}")  # pragma: no cover

    def convert(self, e: FuncCall) -> Fn:
        src = e.args[0]
        target_arg = e.args[1]
        target = getattr(target_arg, "code", "")
        if isinstance(src, Attr) and isinstance(src.obj, Name) and src.obj.id == "prev":
            fld = src.name

            def stored(f: Frame) -> M:
                p = f.prev
                if p is None:  # pragma: no cover
                    raise AssertionError("prev outside an aggregate")
                v = p.fields.get(fld)
                if isinstance(v, M) and v.cur == target:
                    return v
                got = p.conv.get(fld, {}).get(target)
                if got is None:
                    raise Unknown(UnknownReason.MISSING_FACT, f"no {target} conversion stored for a prior action")
                return got

            return stored
        inner = self.compile(src)

        def live(f: Frame) -> M:
            v: M = inner(f)
            if v.cur == target:
                return v
            rate = _fact(lambda: f.ctx.rate(asset(v.cur), asset(target)))
            rec = _fact(lambda: _convert(Money(minor=v.minor, asset=asset(v.cur)), rate, f.ctx.now))
            f.conversions.append(rec)
            return M(rec.amount.minor, target)

        return live

    def aggregate(self, e: Aggregate) -> Fn:
        window = e.window_seconds * US
        where = self.compile(e.where) if e.where is not None else None
        expr = self.compile(e.expr) if e.expr is not None else None
        kind = e.kind
        cur = self.cp.agg_currency.get((e.span.line, e.span.column))
        plan = self._index_plan(e.where) if self.optimise else None

        def candidates(f: Frame, now: int) -> Iterable[Rec]:
            """The actions to visit: an equality bucket when that provably equals a linear scan, else all."""
            if plan is None:
                return f.history
            name, key_fn = plan
            buckets, missing = f.history.index(name)
            if any(p.t_us > now - window for p in missing.values()):
                return f.history  # some action lacks prev.F: the linear scan raises UNKNOWN for it, as before
            try:
                key = key_fn(f)
                return buckets.get(key, {}).values()
            except (Unknown, TypeError):  # absent call field, unhashable value: fall back, same result
                return f.history

        # ``prev.<field>`` (not actor) read straight off the record: same value and same UNKNOWN as compiling it.
        direct = (
            e.expr.name
            if isinstance(e.expr, Attr) and isinstance(e.expr.obj, Name) and e.expr.obj.id == "prev"
            and e.expr.name != "actor"
            else None
        )  # fmt: skip

        fast = self.optimise and where is None and (expr is None or direct is not None)

        def scan(f: Frame, lim: int) -> list[Any]:
            values: list[Any] = []
            saved = f.prev
            try:
                for p in candidates(f, lim + window):
                    if p.t_us <= lim:
                        continue
                    f.prev = p
                    if where is not None and not where(f):
                        continue
                    values.append(expr(f) if expr is not None else 1)
            finally:
                f.prev = saved
            return values

        def agg(f: Frame) -> Any:
            # A-002: (now - window, now]. Every prior action here was decided before this one; one stamped after `now`
            # (clock skew between Guard instances, concurrent decisions) still counts, so the upper bound is dropped:
            # limits can only trip earlier (D-061).
            lim = f.now_us - window
            values = _direct_values(candidates(f, f.now_us), lim, direct) if fast else scan(f, lim)  # fast: no frame
            return _tally(kind, cur, values)

        return agg

    def _index_plan(self, where: Expr | None) -> tuple[str, Fn] | None:
        """Use an equality index when the first-evaluated conjunct of ``where`` is ``prev.F == <call-side value>``.

        Equivalence with the linear scan: ``and`` short-circuits left to right, so for an action whose ``prev.F``
        differs from the key the whole ``where`` is false without evaluating anything else; such actions can be skipped.
        That holds only if evaluating ``prev.F == key`` itself cannot raise: so ``F`` is ``actor`` or a required,
        non-money field (absent values are routed to the linear scan by ``Window.index``), and the key side reads only
        ``call.<field>``, ``agent.id`` or a literal (no facts, no conversions; an absent call field falls back).
        """
        first = where
        while isinstance(first, Binary) and first.op is BinOp.AND:
            first = first.left
        if not (isinstance(first, Binary) and first.op is BinOp.EQ):
            return None
        for prev_side, other in ((first.left, first.right), (first.right, first.left)):
            if not (isinstance(prev_side, Attr) and isinstance(prev_side.obj, Name) and prev_side.obj.id == "prev"):
                continue
            name = prev_side.name
            if name != "actor":
                spec = self.cp.binding.fields.get(name)
                if spec is None or not spec.required or spec.kind is FieldKind.MONEY:
                    return None
            plain_call = isinstance(other, Attr) and isinstance(other.obj, Name) and other.obj.id in {"call", "agent"}
            if plain_call or isinstance(other, (StrLit, IntLit, BoolLit)):
                return name, self.compile(other)
            return None
        return None

    def binary(self, e: Binary) -> Fn:
        left, right = self.compile(e.left), self.compile(e.right)
        op = e.op
        if op is BinOp.AND:
            return lambda f: bool(left(f)) and bool(right(f))
        if op is BinOp.OR:
            return lambda f: bool(left(f)) or bool(right(f))
        if op is BinOp.IN:
            return lambda f: left(f) in right(f)
        if op is BinOp.NOT_IN:
            return lambda f: left(f) not in right(f)
        if op in (BinOp.ADD, BinOp.SUB):
            sign = 1 if op is BinOp.ADD else -1

            def arith(f: Frame) -> Any:
                a, b = left(f), right(f)
                if isinstance(a, M) or isinstance(b, M):
                    if not (isinstance(a, M) and isinstance(b, M)):
                        raise CurrencyMismatchError(f"cannot add {a!r} and {b!r}")
                    _same(a, b)
                    return M(a.minor + sign * b.minor, a.cur)
                return a + sign * b

            return arith
        return lambda f: _cmp(op, left(f), right(f))


@dataclass(frozen=True)
class CompiledPolicy:
    checked: CheckedPolicy
    rules: tuple[tuple[Rule, Fn], ...]
    goals: tuple[Fn | None, ...] = ()  # each goal's ``ensure``, compiled (None: prose-only goal)

    @classmethod
    def of(cls, cp: CheckedPolicy, *, optimise: bool = True) -> CompiledPolicy:
        c = _Compiler(cp, optimise=optimise)
        goals = tuple(None if g.ensure is None else c.compile(g.ensure) for g in cp.policy.goals)
        return cls(cp, tuple((r, c.compile(r.when)) for r in cp.policy.rules), goals)

    def goal_holds(self, index: int, call: Rec, executed_before: Iterable[Rec], ctx: Context) -> bool | None:
        """Does goal ``index``'s ``ensure`` hold for executed action ``call``? None: a fact was unknown.

        ``prev`` ranges over ``executed_before``: the actions executed (allowed) before ``call`` (D-067). Used to
        replay loophole witnesses through the runtime; engine errors propagate.
        """
        fn = self.goals[index]
        if fn is None:
            raise ValueError(f"goal {index} has no ensure clause")
        f = Frame(call, Window(executed_before), ctx)
        try:
            v = fn(f)
        except Unknown:
            return None
        if not isinstance(v, bool):  # pragma: no cover - the checker requires bool
            raise TypeError(f"goal {index} produced {v!r}")
        return v

    def evaluate(self, call: Rec, history: Window | Iterable[Rec], ctx: Context) -> Evaluation:
        """Every rule's outcome. Engine errors propagate to the caller (which denies)."""
        f = Frame(call, history if isinstance(history, Window) else Window(history), ctx)
        denies: list[Rule] = []
        approvals: list[Rule] = []
        allows: list[Rule] = []
        unknown: list[tuple[Rule, UnknownReason, str]] = []
        for rule, fn in self.rules:
            try:
                fired = fn(f)
            except Unknown as u:
                unknown.append((rule, u.reason, u.detail))
                continue
            if not isinstance(fired, bool):  # pragma: no cover - the checker requires bool conditions
                raise TypeError(f"rule {rule.index} produced {fired!r}")
            if fired:
                {"deny": denies, "require_approval": approvals, "allow": allows}[rule.kind.value].append(rule)
        return Evaluation(tuple(denies), tuple(approvals), tuple(allows), tuple(unknown), tuple(f.conversions), f.facts)

    def conversions_for(self, r: Rec, ctx: Context) -> dict[str, dict[str, M]]:
        """Conversions stored with an action at decision time: each money field to each convert() target."""
        out: dict[str, dict[str, M]] = {}
        for name, v in r.fields.items():
            if not isinstance(v, M):
                continue
            for target in sorted(self.checked.convert_targets):
                if target == v.cur:
                    continue
                try:
                    rate = ctx.rate(asset(v.cur), asset(target))
                    rec = _convert(Money(minor=v.minor, asset=asset(v.cur)), rate, ctx.now)
                except (MissingFactError, StaleRateError):
                    continue  # a later aggregate needing it reports UNKNOWN (fail closed)
                out.setdefault(name, {})[target] = M(rec.amount.minor, target)
        return out
