"""PLX static type checker (spec 5.2; docs/PLX.md Section 3).

``check(policy, binding)`` returns a ``CheckedPolicy`` or raises ``PlxTypeError`` listing every problem with its
source position. What it guarantees for the runtime:

* every name, field and function exists, and every operator gets operands of the right type;
* money is never mixed across currencies: arithmetic and comparison need one statically known asset, which a field
  with several possible assets only has behind a guard (``call.currency == "NGN" and ...``, or the ``where`` clause
  of an aggregate) or after ``convert(x, CUR)``, the only way to change currency;
* money literals are exact in their asset's minor unit;
* ``prev`` appears only inside an aggregate, aggregates do not nest, and inside an aggregate ``convert`` of a prior
  action's amount is applied to ``prev.<money field>`` directly, so the runtime can use the converted amount stored
  when that action was decided (history is never re-priced).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field

from qedra.core.models.money import InexactAmountError, Money, asset
from qedra.core.plx.ast import (
    COMPARISONS,
    AggKind,
    Aggregate,
    Attr,
    Binary,
    BinOp,
    BoolLit,
    CurrencyRef,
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
    Policy,
    Span,
    StrLit,
    TargetKind,
)
from qedra.core.plx.binding import Binding, FieldKind

# ---- types -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Prim:
    name: str  # bool, int, str, duration

    def __str__(self) -> str:
        return self.name


BOOL, INT, STR, DURATION = Prim("bool"), Prim("int"), Prim("str"), Prim("duration")


@dataclass(frozen=True, slots=True)
class MoneyT:
    assets: frozenset[str]
    # (root, currency_field) the asset depends on, if it is not fixed; used for narrowing
    source: tuple[str, str] | None = None

    def __str__(self) -> str:
        return "money(" + " | ".join(sorted(self.assets)) + ")"


@dataclass(frozen=True, slots=True)
class ListT:
    elem: Ty

    def __str__(self) -> str:
        return f"list({self.elem})"


@dataclass(frozen=True, slots=True)
class Record:
    """A root (call, prev, user, agent, tx, post_state) or a beneficiary record."""

    name: str

    def __str__(self) -> str:
        return self.name


type Ty = Prim | MoneyT | ListT | Record

BENEFICIARY_FIELDS: Mapping[str, Ty] = {"age": DURATION, "tier": INT, "country": STR}
USER_FIELDS: Mapping[str, Ty] = {"role": STR, "id": STR, "kyc_tier": INT}
AGENT_FIELDS: Mapping[str, Ty] = {"id": STR}
TX_FIELDS: Mapping[str, Ty] = {"to": STR, "from": STR, "value": MoneyT(frozenset({"ETH"}))}


class PlxTypeError(ValueError):
    def __init__(self, problems: list[tuple[Span, str]], source: str = "") -> None:
        self.problems = problems
        lines = source.split("\n")
        parts = []
        for span, msg in problems:
            snippet = ""
            if 1 <= span.line <= len(lines):
                snippet = f"\n  {lines[span.line - 1].strip()}"
            parts.append(f"line {span.line}, column {span.column}: {msg}{snippet}")
        super().__init__("\n".join(parts))


@dataclass(frozen=True, slots=True)
class CheckedPolicy:
    policy: Policy
    binding: Binding
    version: str  # sha256 of the policy source: the policy version recorded with every decision
    max_window_seconds: int  # longest aggregate window (0 if none): bounds history loads and key retention
    convert_targets: frozenset[str]
    money_literals: Mapping[tuple[int, int], Money] = field(compare=False)  # by span (line, column)
    referenced_fields: frozenset[str] = frozenset()  # call.* fields used (coverage report)
    agg_currency: Mapping[tuple[int, int], str] = field(default_factory=dict, compare=False)


# ---- checker -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Env:
    in_agg: bool = False
    narrow: Mapping[tuple[str, str], str] = field(default_factory=dict)  # (root, currency_field) -> asset


class _Checker:
    def __init__(self, policy: Policy, binding: Binding) -> None:
        self.p = policy
        self.b = binding
        self.problems: list[tuple[Span, str]] = []
        self.max_window = 0
        self.converts: set[str] = set()
        self.literals: dict[tuple[int, int], Money] = {}
        self.fields: set[str] = set()
        self.agg_currency: dict[tuple[int, int], str] = {}

    def err(self, span: Span, msg: str) -> None:
        self.problems.append((span, msg))

    def run(self) -> None:
        p, b = self.p, self.b
        if p.target_kind is not b.target_kind or p.target != b.target:
            self.err(p.span, f"policy is for {p.target_kind} {p.target!r} but the binding is for "
                             f"{b.target_kind} {b.target!r}")  # fmt: skip
        for r in p.rules:
            t = self.expr(r.when, _Env())
            if t is not None and t != BOOL:
                self.err(r.span, f"a rule condition must be a bool, not {t}")
        for g in p.goals:
            if g.ensure is not None:
                t = self.expr(g.ensure, _Env())
                if t is not None and t != BOOL:
                    self.err(g.span, f"a goal's ensure must be a bool, not {t}")

    # -- expressions return a type, or None after reporting an error ---------------------------------------------

    def expr(self, e: Expr, env: _Env) -> Ty | None:  # noqa: PLR0911, PLR0912
        match e:
            case BoolLit():
                return BOOL
            case IntLit():
                return INT
            case StrLit():
                return STR
            case DurationLit():
                return DURATION
            case MoneyLit():
                return self.money_lit(e)
            case CurrencyRef():
                self.err(e.span, f"a bare currency ({e.code}) is only valid as convert's second argument")
                return None
            case ListLit():
                return self.list_lit(e, env)
            case Name():
                return self.name(e, env)
            case Attr():
                return self.attr(e, env)
            case FuncCall():
                return self.func(e, env)
            case MethodCall():
                return self.method(e, env)
            case Aggregate():
                return self.aggregate(e, env)
            case Not():
                t = self.expr(e.operand, env)
                if t is not None and t != BOOL:
                    self.err(e.span, f"'not' needs a bool, not {t}")
                return BOOL
            case Neg():
                t = self.expr(e.operand, env)
                if t is None:
                    return None
                if t in (INT, DURATION) or isinstance(t, MoneyT):
                    return t
                self.err(e.span, f"cannot negate {t}")
                return None
            case Binary():
                return self.binary(e, env)
        raise AssertionError(f"unhandled node {e!r}")  # pragma: no cover

    def money_lit(self, e: MoneyLit) -> Ty | None:
        try:
            a = asset(e.asset)
        except KeyError:
            self.err(e.span, f"unknown currency or token {e.asset}")
            return None
        try:
            self.literals[(e.span.line, e.span.column)] = Money.of(e.amount, a)
        except InexactAmountError:
            self.err(e.span, f"{e.amount} {e.asset} is finer than its minor unit ({a.decimals} decimals)")
            return None
        return MoneyT(frozenset({e.asset}))

    def list_lit(self, e: ListLit, env: _Env) -> Ty | None:
        if not e.items:
            self.err(e.span, "empty list")
            return None
        types = [self.expr(i, env) for i in e.items]
        if any(t is None for t in types):
            return None
        first = types[0]
        if first not in (STR, INT):
            self.err(e.span, f"list elements must be strings or integers, not {first}")
            return None
        if any(t != first for t in types):
            self.err(e.span, "list elements must all have the same type")
            return None
        if first is None:  # pragma: no cover - excluded above
            return None
        return ListT(first)

    def name(self, e: Name, env: _Env) -> Ty | None:
        n = e.id
        if n == "prev" and not env.in_agg:
            self.err(e.span, "'prev' is only defined inside an aggregate (sum/count/max ... over ...)")
            return None
        chain_only = {"tx", "post_state"}
        if n in chain_only and self.p.target_kind is not TargetKind.CHAIN:
            self.err(e.span, f"'{n}' is only available in chain policies")
            return None
        if n in {"call", "prev", "user", "agent", "tx", "post_state"}:
            return Record(n)
        if n == "kyc_tier":
            return INT
        if n in self.b.accounts:
            self.err(e.span, f"account {n!r} can only be used as balance_change({n})")
            return None
        self.err(e.span, f"unknown name {n!r}")
        return None

    def attr(self, e: Attr, env: _Env) -> Ty | None:
        base = self.expr(e.obj, env)
        if base is None:
            return None
        if not isinstance(base, Record):
            self.err(e.span, f"{base} has no field {e.name!r}")
            return None
        fields: Mapping[str, Ty]
        if base.name in {"call", "prev"}:
            return self.action_field(base.name, e, env)
        if base.name == "user":
            fields = USER_FIELDS
        elif base.name == "agent":
            fields = AGENT_FIELDS
        elif base.name == "tx":
            fields = TX_FIELDS
        elif base.name == "beneficiary":
            fields = BENEFICIARY_FIELDS
        else:
            self.err(e.span, f'{base.name} has no fields; use {base.name}.invariant("name")')
            return None
        if e.name not in fields:
            self.err(e.span, f"{base.name} has no field {e.name!r} (fields: {', '.join(sorted(fields))})")
            return None
        return fields[e.name]

    def action_field(self, root: str, e: Attr, env: _Env) -> Ty | None:  # noqa: PLR0911
        if e.name == "actor":
            return STR
        spec = self.b.fields.get(e.name)
        if spec is None:
            known = ", ".join(sorted({*self.b.fields, "actor"}))
            self.err(e.span, f"{self.b.target!r} has no field {e.name!r} (fields: {known})")
            return None
        if spec.kind is FieldKind.JSON:
            self.err(e.span, f"{e.name!r} is a structured value (object or array) and cannot be used in rules; "
                             "bind the part you need as its own field")  # fmt: skip
            return None
        if root == "call":
            self.fields.add(e.name)
        if spec.kind is FieldKind.MONEY:
            if spec.currency_field is None:
                return MoneyT(spec.assets)
            fixed = env.narrow.get((root, spec.currency_field))
            if fixed is not None:
                if fixed not in spec.assets:
                    self.err(e.span, f"{root}.{spec.currency_field} == {fixed!r} can never hold: "
                                     f"{e.name} is in {', '.join(sorted(spec.assets))}")  # fmt: skip
                    return None
                return MoneyT(frozenset({fixed}), (root, spec.currency_field))
            return MoneyT(spec.assets, (root, spec.currency_field))
        return {FieldKind.STR: STR, FieldKind.INT: INT, FieldKind.BOOL: BOOL}[spec.kind]

    def func(self, e: FuncCall, env: _Env) -> Ty | None:  # noqa: PLR0911
        f, args = e.func, e.args
        if f == "beneficiary":
            if len(args) != 1:
                self.err(e.span, "beneficiary(...) takes one argument")
                return None
            t = self.expr(args[0], env)
            if t is not None and t != STR:
                self.err(e.span, f"beneficiary(...) takes a string id, not {t}")
            return Record("beneficiary")
        if f == "allowlist":
            if len(args) != 1 or not isinstance(args[0], StrLit):
                self.err(e.span, 'allowlist takes one quoted name: allowlist("counterparties")')
                return None
            return ListT(STR)
        if f == "convert":
            return self.convert(e, env)
        if f == "balance_change":
            if self.p.target_kind is not TargetKind.CHAIN:
                self.err(e.span, "balance_change(...) is only available in chain policies")
                return None
            if len(args) != 1 or not isinstance(args[0], Name) or args[0].id not in self.b.accounts:
                known = ", ".join(sorted(self.b.accounts)) or "none declared"
                self.err(e.span, f"balance_change takes a declared account name ({known})")
                return None
            return MoneyT(frozenset({self.b.accounts[args[0].id]}))
        self.err(e.span, f"unknown function {f!r}")
        return None

    def convert(self, e: FuncCall, env: _Env) -> Ty | None:
        if len(e.args) != 2 or not isinstance(e.args[1], CurrencyRef):
            self.err(e.span, "convert takes an amount and a currency: convert(call.amount, NGN)")
            return None
        target = e.args[1].code
        try:
            asset(target)
        except KeyError:
            self.err(e.args[1].span, f"unknown currency or token {target}")
            return None
        src = e.args[0]
        if (
            env.in_agg
            and _mentions_prev(src)
            and not (isinstance(src, Attr) and isinstance(src.obj, Name) and src.obj.id == "prev")
        ):
            self.err(e.span, "inside an aggregate, convert a prior action's amount directly: convert(prev.amount, X)")
            return None
        t = self.expr(src, env)
        if t is None:
            return None
        if not isinstance(t, MoneyT):
            self.err(e.span, f"convert needs money, not {t}")
            return None
        self.converts.add(target)
        return MoneyT(frozenset({target}))

    def method(self, e: MethodCall, env: _Env) -> Ty | None:
        base = self.expr(e.obj, env)
        if base is None:
            return None
        if base != Record("post_state") or e.method != "invariant":
            self.err(e.span, f"{base} has no method {e.method!r}")
            return None
        if len(e.args) != 1 or not isinstance(e.args[0], StrLit):
            self.err(e.span, 'invariant takes one quoted name: post_state.invariant("solvency")')
            return None
        return BOOL

    def aggregate(self, e: Aggregate, env: _Env) -> Ty | None:  # noqa: PLR0911
        if env.in_agg:
            self.err(e.span, "aggregates cannot be nested")
            return None
        self.max_window = max(self.max_window, e.window_seconds)
        inner = _Env(True, env.narrow)
        if e.where is not None:
            wt = self.expr(e.where, inner)
            if wt is not None and wt != BOOL:
                self.err(e.span, f"'where' needs a bool, not {wt}")
            inner = _Env(True, {**env.narrow, **_guards(e.where)})
        if e.kind is AggKind.COUNT:
            return INT
        if e.expr is None:  # pragma: no cover - the parser gives every non-count aggregate an expression
            raise AssertionError("aggregate without expression")
        if not _mentions_prev(e.expr):
            self.err(e.span, f"{e.kind}(...) must aggregate something of each prior action, e.g. prev.amount")
            return None
        t = self.expr(e.expr, inner)
        if t is None:
            return None
        if isinstance(t, MoneyT):
            if len(t.assets) != 1:
                self.err(e.span, _mixed(t, f"{e.kind} over money"))
                return None
            (self.agg_currency[(e.span.line, e.span.column)],) = t.assets  # empty sum/max is zero of this asset
            return MoneyT(t.assets)  # an aggregate's currency no longer depends on a field
        if t in (INT, DURATION):
            return t
        self.err(e.span, f"cannot {e.kind} {t}")
        return None

    def binary(self, e: Binary, env: _Env) -> Ty | None:  # noqa: PLR0911, PLR0912
        op = e.op
        if op in (BinOp.AND, BinOp.OR):
            lt = self.expr(e.left, env)
            renv = env
            if op is BinOp.AND:
                renv = _Env(env.in_agg, {**env.narrow, **_guards(e.left)})
            rt = self.expr(e.right, renv)
            for t in (lt, rt):
                if t is not None and t != BOOL:
                    self.err(e.span, f"'{op}' needs bools, not {t}")
            return BOOL
        lt, rt = self.expr(e.left, env), self.expr(e.right, env)
        if lt is None or rt is None:
            return None
        if op in (BinOp.IN, BinOp.NOT_IN):
            if not isinstance(rt, ListT):
                self.err(e.span, f"'{op}' needs a list on the right, not {rt}")
                return None
            if lt != rt.elem:
                self.err(e.span, f"'{op}': {lt} cannot be a member of {rt}")
                return None
            return BOOL
        if op in (BinOp.ADD, BinOp.SUB):
            if isinstance(lt, MoneyT) or isinstance(rt, MoneyT):
                return self.same_money(e, lt, rt, f"'{op}'")
            if lt == rt and lt in (INT, DURATION):
                return lt
            self.err(e.span, f"'{op}' needs two numbers, money or durations of one type, not {lt} and {rt}")
            return None
        if op not in COMPARISONS:  # pragma: no cover - every operator is handled above
            raise AssertionError(op)
        if isinstance(lt, MoneyT) or isinstance(rt, MoneyT):
            return None if self.same_money(e, lt, rt, f"'{op}'") is None else BOOL
        if op in (BinOp.EQ, BinOp.NE):
            if lt == rt and lt in (BOOL, INT, STR, DURATION):
                return BOOL
        elif lt == rt and lt in (INT, DURATION):
            return BOOL
        self.err(e.span, f"cannot compare {lt} {op} {rt}")
        return None

    def same_money(self, e: Binary, lt: Ty, rt: Ty, what: str) -> Ty | None:
        if not (isinstance(lt, MoneyT) and isinstance(rt, MoneyT)):
            self.err(e.span, f"{what} cannot mix money with {rt if isinstance(lt, MoneyT) else lt}")
            return None
        for t in (lt, rt):
            if len(t.assets) != 1:
                self.err(e.span, _mixed(t, what))
                return None
        if lt.assets != rt.assets:
            (a,), (b,) = lt.assets, rt.assets
            self.err(e.span, f"{what} mixes {a} and {b}; convert one side explicitly: convert(x, {b})")
            return None
        return MoneyT(lt.assets)


def _mixed(t: MoneyT, what: str) -> str:
    cur = ", ".join(sorted(t.assets))
    if t.source is None:
        return f"{what} needs one currency; this amount may be any of {cur}"
    root, cf = t.source
    first = sorted(t.assets)[0]
    return (f"{what} needs one currency, but {root}.<amount> may be any of {cur}: guard it "
            f'({root}.{cf} == "{first}" and ...) or convert it (convert(x, {first}))')  # fmt: skip


def _guards(e: Expr) -> dict[tuple[str, str], str]:
    """Currency facts implied when ``e`` is true: top-level conjuncts ``<root>.<field> == "<CODE>"``."""
    out: dict[tuple[str, str], str] = {}
    if isinstance(e, Binary) and e.op is BinOp.AND:
        out.update(_guards(e.left))
        out.update(_guards(e.right))
    elif isinstance(e, Binary) and e.op is BinOp.EQ:
        for a, b in ((e.left, e.right), (e.right, e.left)):
            if (
                isinstance(a, Attr)
                and isinstance(a.obj, Name)
                and a.obj.id in {"call", "prev"}
                and isinstance(b, StrLit)
            ):
                out[(a.obj.id, a.name)] = b.value
    return out


def _mentions_prev(e: Expr) -> bool:  # noqa: PLR0911
    match e:
        case Name():
            return e.id == "prev"
        case Attr():
            return _mentions_prev(e.obj)
        case FuncCall() | MethodCall():
            return any(_mentions_prev(a) for a in e.args) or (isinstance(e, MethodCall) and _mentions_prev(e.obj))
        case Not() | Neg():
            return _mentions_prev(e.operand)
        case Binary():
            return _mentions_prev(e.left) or _mentions_prev(e.right)
        case ListLit():
            return any(_mentions_prev(i) for i in e.items)
        case Aggregate():
            return False
    return False


def policy_version(policy: Policy) -> str:
    return hashlib.sha256(policy.source.encode()).hexdigest()


def check(policy: Policy, binding: Binding) -> CheckedPolicy:
    """Type-check ``policy`` against ``binding``. Raises ``PlxTypeError`` listing every problem."""
    c = _Checker(policy, binding)
    c.run()
    if c.problems:
        raise PlxTypeError(sorted(c.problems, key=lambda p: (p[0].line, p[0].column)), policy.source)
    return CheckedPolicy(
        policy=policy,
        binding=binding,
        version=policy_version(policy),
        max_window_seconds=c.max_window,
        convert_targets=frozenset(c.converts),
        money_literals=c.literals,
        referenced_fields=frozenset(c.fields),
        agg_currency=c.agg_currency,
    )
