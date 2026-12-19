"""Z3 encoding of a checked PLX policy over a bounded sequence of actions (spec 5.3).

The encoding mirrors the runtime (``qedra.core.runtime.evaluator`` and ``engine.decide_outcome``) rule for rule, so
that every witness the solver finds can be replayed through the runtime and must reproduce (rule 3):

* Actions ``0..k-1`` are decided in order. Each has a time ``t`` (integer seconds, non-decreasing), an actor, the
  binding's fields, the session's user facts, chain facts and the rates in force when it is decided.
* Every expression evaluates to a value plus two disjoint flags: ``unk`` (the runtime raises UNKNOWN: a missing
  optional argument, an unconfigured rate or allowlist, an unregistered beneficiary's tier) and ``err`` (the runtime
  raises an engine error, e.g. comparing money of two currencies). ``and``/``or`` short-circuit left to right and
  operands evaluate left to right exactly as in the runtime, so the *first* raise wins, as it does there.
* An aggregate over action ``i`` visits every earlier action ``j < i`` that is counted (ALLOWED or HELD for rules;
  executed, i.e. ALLOWED, for goals) and decided within ``t_i - window < t_j`` (A-002, D-064), in order.
* Decisions follow the runtime: an engine error or a firing deny → DENY; else an unknown → HOLD; else no allow →
  DENY (D-060); else outstanding approvals → HOLD; else ALLOW.
* Strings (actors, roles, beneficiaries, currencies...) are integer codes: every string the policy, its facts or its
  binding mention gets a fixed code; any other code is "some other string" and decodes to a fresh name.
* Conversion uses :func:`qedra.core.analysis.smt.convert_minor_units_z3`, the twin of the runtime's (A-001). A
  prior action's conversion is the one stored when it was decided, at the rate then in force (never re-priced).

Assumptions recorded on every result (``Encoding.assumptions``): configured rates are fresh at every decision and lie
within their declared bounds; held actions are never approved within the sequence (an approved hold is executed by
a human, spec 2A); the session always has an active role and the user facts are present.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from typing import Any, cast

import z3

from qedra.core.analysis.smt import Query, convert_minor_units_z3, rate_bounds
from qedra.core.models.money import asset
from qedra.core.plx.ast import (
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
    RuleKind,
    StrLit,
    TargetKind,
)
from qedra.core.plx.binding import FieldKind, FieldSpec
from qedra.core.plx.types import CheckedPolicy

LITERAL_CODE_BASE = 1_000_000


class EncodingError(ValueError):
    """The policy uses something the encoder does not model; analysis reports UNKNOWN(unsupported_feature)."""


# ---- facts the analysis runs under --------------------------------------------------------------------------------


@dataclass(frozen=True)
class RateSpec:
    """An owner-configured rate ``base -> quote`` (major units). ``lo``/``hi`` bound a moving rate (spec 5.2)."""

    current: Fraction
    lo: Fraction | None = None
    hi: Fraction | None = None

    def __post_init__(self) -> None:
        lo, hi = self.bounds
        if not (0 < lo <= self.current <= hi):
            raise ValueError("need 0 < lo <= current <= hi")

    @property
    def bounds(self) -> tuple[Fraction, Fraction]:
        return (self.lo if self.lo is not None else self.current, self.hi if self.hi is not None else self.current)

    @property
    def fixed(self) -> bool:
        lo, hi = self.bounds
        return lo == hi


class RateMode(StrEnum):
    CURRENT = "current"  # every rate at its current value (linear)
    LOW = "low"  # every rate at its lower bound (linear)
    HIGH = "high"  # every rate at its upper bound (linear)
    SYMBOLIC = "symbolic"  # every rate a bounded symbolic rational per decision (nonlinear; the sound search)


@dataclass(frozen=True)
class AnalysisFacts:
    """The facts the analysis may assume. Anything not listed is treated as the runtime would: missing → UNKNOWN."""

    rates: Mapping[tuple[str, str], RateSpec] = field(default_factory=dict)
    allowlists: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # Beneficiary registry: id -> first_seen (seconds on the analysis clock). None = symbolic: any registry the
    # owner might hold (each beneficiary registered or not, first seen at any time), consistent across actions.
    beneficiaries: Mapping[str, int] | None = None
    # Chain policies: account -> money field whose amount leaves that account. With a link, balance_change(account)
    # is exactly minus the amount when it is in the account's asset, and 0 otherwise (D-069). Without one the
    # simulated balance change is unconstrained, so witnesses may pair a large transfer with a small balance change.
    outflows: Mapping[str, str] = field(default_factory=dict)


# ---- symbolic values ----------------------------------------------------------------------------------------------


class K(StrEnum):
    BOOL = "bool"
    INT = "int"  # also durations (seconds) and string codes are kept apart by kind
    DUR = "duration"
    STR = "str"
    MONEY = "money"
    LIST = "list"


@dataclass(frozen=True)
class V:
    """A symbolic value. ``x`` is the Z3 term (money: the minor amount); ``cur`` the currency code (money only)."""

    kind: K
    x: Any  # z3 term; for LIST: tuple[V, ...]
    unk: z3.BoolRef
    err: z3.BoolRef
    cur: Any = None


@dataclass
class _Action:
    t: z3.ArithRef
    actor: z3.ArithRef
    fields: dict[str, Any]  # name -> z3 term (money: amount)
    present: dict[str, z3.BoolRef]  # optional fields
    cur: dict[str, z3.ArithRef]  # money field -> currency code
    role: z3.ArithRef
    user_id: z3.ArithRef
    kyc: z3.ArithRef
    rates: dict[tuple[str, str], Any]  # rate in force at this decision (Fraction or z3 Real)
    invariants: dict[str, z3.BoolRef] = field(default_factory=dict)
    balances: dict[str, z3.ArithRef] = field(default_factory=dict)
    tx: dict[str, Any] = field(default_factory=dict)
    ben_reg: z3.BoolRef | None = None  # symbolic registry: is call.to registered
    ben_first: z3.ArithRef | None = None
    ben_tier: z3.ArithRef | None = None
    ben_country: z3.ArithRef | None = None
    # decision outputs, per policy (index into Encoding.policies)
    deny: dict[int, z3.BoolRef] = field(default_factory=dict)
    hold: dict[int, z3.BoolRef] = field(default_factory=dict)
    allow: dict[int, z3.BoolRef] = field(default_factory=dict)
    fired: dict[tuple[int, int], z3.BoolRef] = field(default_factory=dict)  # (policy, rule) -> fired, no raise
    raised: dict[tuple[int, int], z3.BoolRef] = field(default_factory=dict)  # (policy, rule) -> unknown
    conv: dict[tuple[str, str], V] = field(default_factory=dict)  # (field, target) -> stored conversion


class Mode(StrEnum):
    RULES = "rules"  # prev ranges over counted actions (ALLOWED or HELD)
    GOAL = "goal"  # prev ranges over executed actions (ALLOWED)


class Encoding:
    """The symbolic sequence of ``k`` decisions for one policy, inside one :class:`Query`."""

    def __init__(  # noqa: PLR0912 - one validation step per policy feature
        self,
        policies: CheckedPolicy | Sequence[CheckedPolicy],
        facts: AnalysisFacts,
        k: int,
        *,
        rate_mode: RateMode = RateMode.CURRENT,
        relax_aggregates: bool = False,
    ) -> None:
        if k < 1:
            raise ValueError("need at least one action")
        self.policies: tuple[CheckedPolicy, ...] = (
            (policies,) if isinstance(policies, CheckedPolicy) else tuple(policies)
        )
        if not self.policies:
            raise ValueError("need a policy")
        self.cp = self.policies[0]  # the policy expressions are currently evaluated for (spans are per policy)
        self.p = 0
        self.b = self.cp.binding
        for other in self.policies[1:]:
            if (other.binding.target_kind, other.binding.target, dict(other.binding.fields)) != (
                self.b.target_kind,
                self.b.target,
                dict(self.b.fields),
            ):
                raise ValueError("policies compared over one sequence must share their binding")
        self.facts = facts
        self.ben_key = self._beneficiary_key()
        self.k = k
        self.rate_mode = rate_mode
        self.relax = relax_aggregates
        self.q = Query()
        self.ctx = self.q.ctx
        self.T = z3.BoolVal(True, self.ctx)
        self.F = z3.BoolVal(False, self.ctx)
        self.codes: dict[str, int] = {}
        self._relaxed: dict[str, z3.ArithRef] = {}
        self._collect_strings()
        self._fresh = 0
        self.assumptions: list[str] = [
            "configured rates are fresh at every decision",
            "held actions are not approved within the sequence",
            "the session has an active role and user facts",
        ]
        for acct, fld in sorted(facts.outflows.items()):
            self.assumptions.append(f"balance_change({acct}) is minus call.{fld} in {acct}'s asset, else 0")
        self.acts: list[_Action] = [self._action(i) for i in range(k)]
        for i in range(1, k):
            self.q.add(self.acts[i - 1].t <= self.acts[i].t)
        self._symbolic_registry_consistency()
        for i in range(k):
            for pi, cp in enumerate(self.policies):
                self._use(pi, cp)
                self._decide(i)
        self._use(0, self.policies[0])
        for j, a in enumerate(self.acts):  # every conversion the runtime stores, for the round-trip check
            for fld in sorted(a.cur):
                for target in sorted(self.cp.convert_targets):
                    self.stored_conversion(j, fld, target)
        for i, a in enumerate(self.acts):
            for pi in range(len(self.policies)):
                self.q.watch(f"decision_{pi}_{i}", z3.If(a.allow[pi], 0, z3.If(a.hold[pi], 1, 2)))

    def _use(self, pi: int, cp: CheckedPolicy) -> None:
        self.p, self.cp = pi, cp

    # ---- strings ------------------------------------------------------------------------------------------------

    def _collect_strings(self) -> None:
        found: set[str] = set()

        def walk(e: Any) -> None:
            if isinstance(e, StrLit):
                found.add(e.value)
            for v in _slot_values(e):
                if isinstance(v, tuple | list):
                    for x in v:
                        walk(x)
                elif hasattr(v, "span"):
                    walk(v)

        for cp in self.policies:
            for r in cp.policy.rules:
                walk(r.when)
                if r.role:
                    found.add(r.role)
            for g in cp.policy.goals:
                if g.ensure is not None:
                    walk(g.ensure)
        for f in self.b.fields.values():
            found |= set(f.assets)
        for items in self.facts.allowlists.values():
            found |= set(items)
        if self.facts.beneficiaries is not None:
            found |= set(self.facts.beneficiaries)
        for base, quote in self.facts.rates:
            found |= {base, quote}
        found |= set(self.b.accounts.values())
        if self.b.target_kind is TargetKind.CHAIN:
            found.add("ETH")
        for i, s in enumerate(sorted(found)):
            self.codes[s] = LITERAL_CODE_BASE + i  # free strings take small codes, so witnesses read as fresh names

    def code(self, s: str) -> z3.ArithRef:
        return z3.IntVal(self.codes[s], self.ctx)

    def decode_str(self, n: int, prefix: str) -> str:
        for s, c in self.codes.items():
            if c == n:
                return s
        return f"{prefix}-{n}"

    def _str_var(self, name: str) -> z3.ArithRef:
        v = self.q.int_var(name)
        self.q.add(v >= 1)
        return v

    # ---- one action's symbols -------------------------------------------------------------------------------------

    def _rate_term(self, i: int, pair: tuple[str, str], spec: RateSpec) -> Any:
        if self.rate_mode is RateMode.CURRENT or spec.fixed:
            return spec.current
        lo, hi = spec.bounds
        if self.rate_mode is RateMode.LOW:
            return lo
        if self.rate_mode is RateMode.HIGH:
            return hi
        r = self.q.real_var(f"rate_{pair[0]}_{pair[1]}_{i}")
        self.q.add(rate_bounds(r, lo, hi))
        return r

    def _action(self, i: int) -> _Action:
        q = self.q
        a = _Action(
            t=q.int_var(f"t_{i}"),
            actor=self._str_var(f"actor_{i}"),
            fields={},
            present={},
            cur={},
            role=self._str_var(f"role_{i}"),
            user_id=self._str_var(f"user_{i}"),
            kyc=q.int_var(f"kyc_{i}"),
            rates={p: self._rate_term(i, p, s) for p, s in sorted(self.facts.rates.items())},
        )
        for name, spec in sorted(self.b.fields.items()):
            self._field(i, a, name, spec)
        for name, spec in sorted(self.b.fields.items()):
            if spec.kind is FieldKind.MONEY:
                if spec.currency_field is not None:
                    c = a.fields[spec.currency_field]
                    q.add(z3.Or([c == self.code(x) for x in sorted(spec.assets)]))
                    a.cur[name] = c
                else:
                    (only,) = spec.assets
                    a.cur[name] = self.code(only)
        if self.b.target_kind is TargetKind.CHAIN:
            for inv in sorted(self._invariant_names()):
                a.invariants[inv] = q.bool_var(f"inv_{inv}_{i}")
            for acct in sorted(self.b.accounts):
                a.balances[acct] = q.int_var(f"bal_{acct}_{i}")
                fld = self.facts.outflows.get(acct)
                if fld is not None:
                    same = a.cur[fld] == self.code(self.b.accounts[acct])
                    q.add(a.balances[acct] == z3.If(same, -a.fields[fld], 0))
            a.tx = {"to": self._str_var(f"tx_to_{i}"), "from": self._str_var(f"tx_from_{i}"),
                    "value": q.int_var(f"tx_value_{i}")}  # fmt: skip
            q.add(a.tx["value"] >= 0)
        if self.facts.beneficiaries is None:
            a.ben_reg = q.bool_var(f"ben_reg_{i}")
            a.ben_first = q.int_var(f"ben_first_{i}")
            a.ben_tier = q.int_var(f"ben_tier_{i}")
            a.ben_country = self._str_var(f"ben_country_{i}")
        return a

    def _field(self, i: int, a: _Action, name: str, spec: FieldSpec) -> None:
        q = self.q
        if spec.kind is FieldKind.STR:
            v: Any = self._str_var(f"f_{name}_{i}")
        elif spec.kind is FieldKind.BOOL:
            v = q.bool_var(f"f_{name}_{i}")
        else:  # INT, MONEY (minor amount)
            v = q.int_var(f"f_{name}_{i}")
            if spec.minimum is not None:
                q.add(v >= spec.minimum)
        a.fields[name] = v
        if not spec.required:
            a.present[name] = q.bool_var(f"has_{name}_{i}")

    def _beneficiary_key(self) -> str:
        """The call field the policies look beneficiaries up by (``beneficiary(call.<field>)``); ``to`` if none.

        The symbolic registry gives one record per value of that field, so every lookup must use the same field."""
        keys: set[str] = set()

        def walk(e: Any) -> None:
            if isinstance(e, FuncCall) and e.func == "beneficiary" and e.args:
                arg = e.args[0]
                if isinstance(arg, Attr) and isinstance(arg.obj, Name) and arg.obj.id == "call":
                    keys.add(arg.name)
                else:
                    keys.add("<expression>")
            for v in _slot_values(e):
                if isinstance(v, tuple | list):
                    for x in v:
                        walk(x)
                elif hasattr(v, "span"):
                    walk(v)

        for cp in self.policies:
            for r in cp.policy.rules:
                walk(r.when)
            for g in cp.policy.goals:
                if g.ensure is not None:
                    walk(g.ensure)
        return keys.pop() if len(keys) == 1 else "to"

    def _invariant_names(self) -> set[str]:
        names: set[str] = set()

        def walk(e: Any) -> None:
            if isinstance(e, MethodCall) and e.method == "invariant" and e.args and isinstance(e.args[0], StrLit):
                names.add(e.args[0].value)
            for v in _slot_values(e):
                if isinstance(v, tuple | list):
                    for x in v:
                        walk(x)
                elif hasattr(v, "span"):
                    walk(v)

        for cp in self.policies:
            for r in cp.policy.rules:
                walk(r.when)
            for g in cp.policy.goals:
                if g.ensure is not None:
                    walk(g.ensure)
        return names

    def _symbolic_registry_consistency(self) -> None:
        """Symbolic registry: one beneficiary has one record, keyed on the field the policies look them up by."""
        key = self.ben_key
        if self.facts.beneficiaries is not None or key not in self.b.fields:
            return
        for i in range(self.k):
            for j in range(i):
                ai, aj = self.acts[i], self.acts[j]
                same = ai.fields[key] == aj.fields[key]
                assert ai.ben_reg is not None  # noqa: S101 - set together above
                assert aj.ben_reg is not None  # noqa: S101
                same_record = z3.And(ai.ben_reg == aj.ben_reg, ai.ben_first == aj.ben_first,
                                     ai.ben_tier == aj.ben_tier, ai.ben_country == aj.ben_country)  # fmt: skip
                self.q.add(z3.Implies(same, same_record))

    # ---- conversion -------------------------------------------------------------------------------------------------

    def _convert(self, i: int, amount: Any, cur: Any, target: str) -> V:
        """Live conversion at action i's decision (rate in force then). Missing pair → UNKNOWN, as at runtime."""
        tcode = self.code(target)
        tdec = asset(target).decimals
        out: Any = amount
        unk: Any = cur != tcode
        for (base, quote), _spec in sorted(self.facts.rates.items()):
            if quote != target:
                continue
            rate = self.acts[i].rates[(base, quote)]
            conv = convert_minor_units_z3(amount, asset(base).decimals, tdec, rate)
            out = z3.If(cur == self.code(base), conv, out)
            unk = z3.And(unk, cur != self.code(base))
        return V(K.MONEY, out, z3.simplify(unk), self.F, tcode)

    def stored_conversion(self, j: int, fld: str, target: str) -> V:
        a = self.acts[j]
        key = (fld, target)
        if key not in a.conv:
            c = a.conv[key] = self._convert(j, a.fields[fld], a.cur[fld], target)
            self.q.watch(f"conv_{j}_{fld}_{target}", c.x)
            self.q.watch(f"conv_unk_{j}_{fld}_{target}", c.unk)
        return a.conv[key]

    # ---- expressions --------------------------------------------------------------------------------------------

    def ok(self, *vs: V) -> z3.BoolRef:
        return z3.And([z3.Not(z3.Or(v.unk, v.err)) for v in vs]) if vs else self.T

    def _const(self, kind: K, x: Any, cur: Any = None) -> V:
        return V(kind, x, self.F, self.F, cur)

    def ev(self, e: Expr, i: int, j: int | None, mode: Mode) -> V:  # noqa: PLR0911, PLR0912
        match e:
            case BoolLit():
                return self._const(K.BOOL, z3.BoolVal(e.value, self.ctx))
            case IntLit():
                return self._const(K.INT, z3.IntVal(e.value, self.ctx))
            case StrLit():
                return self._const(K.STR, self.code(e.value))
            case DurationLit():
                return self._const(K.DUR, z3.IntVal(e.seconds, self.ctx))
            case MoneyLit():
                m = self.cp.money_literals[(e.span.line, e.span.column)]
                return self._const(K.MONEY, z3.IntVal(m.minor, self.ctx), self.code(m.asset.code))
            case ListLit():
                items = tuple(self.ev(x, i, j, mode) for x in e.items)
                return V(K.LIST, items, *self._seq_raise(items))
            case Name():
                if e.id == "kyc_tier":
                    return self._const(K.INT, self.acts[i].kyc)
                raise EncodingError(f"bare name {e.id} has no value")
            case Attr():
                return self.attr(e, i, j, mode)
            case FuncCall():
                return self.func(e, i, j, mode)
            case MethodCall():
                if self.b.target_kind is not TargetKind.CHAIN:
                    return V(K.BOOL, self.F, self.T, self.F)
                arg = e.args[0]
                if not isinstance(arg, StrLit):
                    raise EncodingError("invariant takes a quoted name")
                return self._const(K.BOOL, self.acts[i].invariants[arg.value])
            case Aggregate():
                return self.aggregate(e, i, mode)
            case Not():
                v = self.ev(e.operand, i, j, mode)
                return V(K.BOOL, z3.Not(v.x), v.unk, v.err)
            case Neg():
                v = self.ev(e.operand, i, j, mode)
                return V(v.kind, -v.x, v.unk, v.err, v.cur)
            case Binary():
                return self.binary(e, i, j, mode)
            case CurrencyRef():
                raise EncodingError("bare currency")
        raise EncodingError(f"cannot encode {type(e).__name__}")

    def _seq_raise(self, vs: Sequence[V]) -> tuple[z3.BoolRef, z3.BoolRef]:
        """Operands evaluated left to right: the first one that raises decides unknown vs error."""
        unk, err = self.F, self.F
        okp = self.T
        for v in vs:
            unk = z3.Or(unk, z3.And(okp, v.unk))
            err = z3.Or(err, z3.And(okp, v.err))
            okp = z3.And(okp, self.ok(v))
        return unk, err

    def attr(self, e: Attr, i: int, j: int | None, mode: Mode) -> V:  # noqa: PLR0911, PLR0912
        obj, n = e.obj, e.name
        if isinstance(obj, FuncCall) and obj.func == "beneficiary":
            return self.beneficiary(obj, n, i, j, mode)
        if not isinstance(obj, Name):
            raise EncodingError("attribute of an expression")
        a = self.acts[i]
        if obj.id in {"call", "prev"}:
            idx = i if obj.id == "call" else j
            if idx is None:
                raise EncodingError("prev outside an aggregate")
            r = self.acts[idx]
            if n == "actor":
                return self._const(K.STR, r.actor)
            spec = self.b.fields.get(n)
            if spec is None:
                raise EncodingError(f"no field {n}")
            unk = z3.Not(r.present[n]) if n in r.present else self.F
            if spec.kind is FieldKind.MONEY:
                return V(K.MONEY, r.fields[n], unk, self.F, r.cur[n])
            kind = {FieldKind.STR: K.STR, FieldKind.INT: K.INT, FieldKind.BOOL: K.BOOL}[spec.kind]
            return V(kind, r.fields[n], unk, self.F)
        if obj.id == "agent":
            return self._const(K.STR, a.actor)
        if obj.id == "user":
            if n == "role":
                return self._const(K.STR, a.role)
            if n == "id":
                return self._const(K.STR, a.user_id)
            return self._const(K.INT, a.kyc)
        if obj.id == "tx":
            if self.b.target_kind is not TargetKind.CHAIN:
                return V(K.STR, z3.IntVal(0, self.ctx), self.F, self.T)  # runtime: KeyError → engine error
            if n == "value":
                return self._const(K.MONEY, a.tx["value"], self.code("ETH") if "ETH" in self.codes else None)
            return self._const(K.STR, a.tx[n])
        raise EncodingError(f"unknown root {obj.id}")

    def beneficiary(self, call: FuncCall, n: str, i: int, j: int | None, mode: Mode) -> V:
        key = self.ev(call.args[0], i, j, mode)
        a = self.acts[i]
        reg = self.facts.beneficiaries
        if reg is None:
            if not (isinstance(call.args[0], Attr) and call.args[0].name == self.ben_key and
                    isinstance(call.args[0].obj, Name) and call.args[0].obj.id == "call"):  # fmt: skip
                raise EncodingError("symbolic beneficiary registry supports one key, beneficiary(call.<field>), "
                                    "used by every lookup")  # fmt: skip
            assert a.ben_reg is not None  # noqa: S101
            assert a.ben_first is not None  # noqa: S101
            if n == "age":
                sym_age = z3.If(a.ben_reg, z3.If(a.t - a.ben_first > 0, a.t - a.ben_first, 0), 0)
                return V(K.DUR, sym_age, key.unk, key.err)
            missing = z3.And(self.ok(key), z3.Not(a.ben_reg))
            x = a.ben_tier if n == "tier" else a.ben_country
            return V(K.INT if n == "tier" else K.STR, x, z3.Or(key.unk, missing), key.err)
        if n != "age":
            raise EncodingError("a concrete registry carries first-seen times only (tier/country: use symbolic)")
        age: Any = z3.IntVal(0, self.ctx)
        for bid, first in sorted(reg.items()):
            d = a.t - first
            age = z3.If(key.x == self.code(bid), z3.If(d > 0, d, 0), age)
        return V(K.DUR, age, key.unk, key.err)

    def func(self, e: FuncCall, i: int, j: int | None, mode: Mode) -> V:
        if e.func == "allowlist":
            arg = e.args[0]
            name = arg.value if isinstance(arg, StrLit) else ""
            items = self.facts.allowlists.get(name)
            if items is None:
                return V(K.LIST, (), self.T, self.F)  # runtime: missing allowlist → UNKNOWN
            return self._const(K.LIST, tuple(self._const(K.STR, self.code(s)) for s in sorted(items)))
        if e.func == "balance_change":
            arg = e.args[0]
            acct = arg.id if isinstance(arg, Name) else ""
            if acct not in self.acts[i].balances:
                return V(K.MONEY, z3.IntVal(0, self.ctx), self.T, self.F, None)
            return self._const(K.MONEY, self.acts[i].balances[acct], self.code(self.b.accounts[acct]))
        if e.func == "convert":
            src, tgt = e.args
            target = getattr(tgt, "code", "")
            if isinstance(src, Attr) and isinstance(src.obj, Name) and src.obj.id == "prev":
                if j is None:
                    raise EncodingError("prev outside an aggregate")
                v = self.ev(src, i, j, mode)
                stored = self.stored_conversion(j, src.name, target)
                same = v.cur == self.code(target)
                x = z3.If(same, v.x, stored.x)
                unk = z3.Or(v.unk, z3.And(self.ok(v), z3.Not(same), stored.unk))
                return V(K.MONEY, x, unk, v.err, self.code(target))
            v = self.ev(src, i, j, mode)
            c = self._convert(i, v.x, v.cur, target)
            return V(K.MONEY, c.x, z3.Or(v.unk, z3.And(self.ok(v), c.unk)), v.err, c.cur)
        raise EncodingError(f"unknown function {e.func}")

    def binary(self, e: Binary, i: int, j: int | None, mode: Mode) -> V:
        op = e.op
        if op in (BinOp.AND, BinOp.OR):
            a = self.ev(e.left, i, j, mode)
            b = self.ev(e.right, i, j, mode)
            go_on = z3.And(self.ok(a), a.x if op is BinOp.AND else z3.Not(a.x))
            unk = z3.Or(a.unk, z3.And(go_on, b.unk))
            err = z3.Or(a.err, z3.And(go_on, b.err))
            x = z3.And(a.x, b.x) if op is BinOp.AND else z3.Or(a.x, b.x)
            return V(K.BOOL, x, unk, err)
        a = self.ev(e.left, i, j, mode)
        b = self.ev(e.right, i, j, mode)
        unk, err = self._seq_raise((a, b))
        okab = self.ok(a, b)
        if op in (BinOp.IN, BinOp.NOT_IN):
            if b.kind is not K.LIST:
                raise EncodingError("'in' needs a list")
            member = z3.Or([a.x == item.x for item in b.x]) if b.x else self.F
            return V(K.BOOL, member if op is BinOp.IN else z3.Not(member), unk, err)
        mismatch = self.F
        if a.kind is K.MONEY or b.kind is K.MONEY:
            comparable = a.cur is not None and b.cur is not None and a.kind is b.kind
            mismatch = a.cur != b.cur if comparable else self.T
            err = z3.Or(err, z3.And(okab, mismatch))
        if op in (BinOp.ADD, BinOp.SUB):
            x = a.x + b.x if op is BinOp.ADD else a.x - b.x
            return V(a.kind, x, unk, err, a.cur)
        return V(K.BOOL, _compare(op, a.x, b.x), unk, err)

    def counted(self, j: int, mode: Mode) -> z3.BoolRef:
        a = self.acts[j]
        if self.p not in a.allow:
            raise EncodingError("decision of a later action used")
        return a.allow[self.p] if mode is Mode.GOAL else z3.Or(a.allow[self.p], a.hold[self.p])

    def aggregate(self, e: Aggregate, i: int, mode: Mode) -> V:
        cur_code = None
        cur = self.cp.agg_currency.get((e.span.line, e.span.column))
        if cur is not None:
            cur_code = self.code(cur)
        if self.relax:  # over-approximation: the aggregate may take any value (a count is never negative)
            key = f"relaxed_{e.span.line}_{e.span.column}_{i}_{mode.value}"
            v = self._relaxed.get(key)
            if v is None:
                v = self._relaxed[key] = self.q.int_var(key)
                if e.kind is AggKind.COUNT:
                    self.q.add(v >= 0)
            if e.kind is AggKind.COUNT:
                return self._const(K.INT, v)
            return self._const(K.MONEY if cur is not None else K.INT, v, cur_code)
        ti = self.acts[i].t
        unk, err = self.F, self.F
        total: Any = z3.IntVal(0, self.ctx)
        has: Any = self.F
        mx: Any = z3.IntVal(0, self.ctx)
        for j in range(i):
            inw = z3.And(self.counted(j, mode), self.acts[j].t > ti - e.window_seconds)
            okp = z3.Not(z3.Or(unk, err))
            if e.where is not None:
                w = self.ev(e.where, i, j, mode)
                unk = z3.Or(unk, z3.And(okp, inw, w.unk))
                err = z3.Or(err, z3.And(okp, inw, w.err))
                sel = z3.And(inw, self.ok(w), w.x)
            else:
                sel = inw
            okp = z3.Not(z3.Or(unk, err))
            if e.expr is not None:
                x = self.ev(e.expr, i, j, mode)
                unk = z3.Or(unk, z3.And(okp, sel, x.unk))
                bad_cur = (x.cur != cur_code) if (cur_code is not None and x.cur is not None) else self.F
                err = z3.Or(err, z3.And(okp, sel, z3.Or(x.err, z3.And(self.ok(x), bad_cur))))
                val = x.x
            else:
                val = z3.IntVal(1, self.ctx)
            total = total + z3.If(sel, val, 0)
            mx = z3.If(sel, z3.If(has, z3.If(val > mx, val, mx), val), mx)
            has = z3.Or(has, sel)
        x_out = total if e.kind in (AggKind.SUM, AggKind.COUNT) else mx
        kind = K.INT if e.kind is AggKind.COUNT or cur_code is None else K.MONEY
        return V(kind, x_out, z3.simplify(unk), z3.simplify(err), cur_code if kind is K.MONEY else None)

    # ---- decisions ----------------------------------------------------------------------------------------------

    def _decide(self, i: int) -> None:
        a = self.acts[i]
        deny_fired: list[z3.BoolRef] = []
        unknown: list[z3.BoolRef] = []
        any_err: list[z3.BoolRef] = []
        allow_fired: list[z3.BoolRef] = []
        approval_fired: list[z3.BoolRef] = []
        for r in self.cp.policy.rules:
            v = self.ev(r.when, i, None, Mode.RULES)
            fired = z3.And(self.ok(v), v.x)
            a.fired[(self.p, r.index)] = fired
            a.raised[(self.p, r.index)] = v.unk
            any_err.append(v.err)
            unknown.append(v.unk)
            {RuleKind.DENY: deny_fired, RuleKind.ALLOW: allow_fired,
             RuleKind.REQUIRE_APPROVAL: approval_fired}[r.kind].append(fired)  # fmt: skip
        err = z3.Or(any_err) if any_err else self.F
        deny = z3.Or(err, z3.Or(deny_fired) if deny_fired else self.F)
        unk = z3.Or(unknown) if unknown else self.F
        allowed_by_rule = z3.Or(allow_fired) if allow_fired else self.F
        approvals = z3.Or(approval_fired) if approval_fired else self.F
        a.deny[self.p] = z3.Or(deny, z3.And(z3.Not(unk), z3.Not(allowed_by_rule)))
        a.hold[self.p] = z3.And(z3.Not(deny), z3.Or(unk, z3.And(allowed_by_rule, approvals)))
        a.allow[self.p] = z3.And(z3.Not(deny), z3.Not(unk), allowed_by_rule, z3.Not(approvals))

    def goal_violated_at(self, goal_index: int, i: int) -> z3.BoolRef:
        """Executed action ``i`` breaks goal ``goal_index`` of the first policy (its ``ensure`` is false)."""
        self._use(0, self.policies[0])
        g = self.cp.policy.goals[goal_index]
        if g.ensure is None:
            raise EncodingError("prose-only goal")
        v = self.ev(g.ensure, i, None, Mode.GOAL)
        return z3.And(self.acts[i].allow[0], self.ok(v), z3.Not(v.x))

    def any_goal_violation(self, goal_index: int) -> z3.BoolRef:
        return z3.Or([self.goal_violated_at(goal_index, i) for i in range(self.k)])


def _slot_values(e: Any) -> Iterable[Any]:
    slots = getattr(type(e), "__slots__", ())
    if slots:
        return [getattr(e, s) for s in slots if hasattr(e, s)]
    return list(getattr(e, "__dict__", {}).values())


def _compare(op: BinOp, p: Any, r: Any) -> z3.BoolRef:
    """``p <op> r`` for the comparison operators (z3 overloads them on terms)."""
    if op is BinOp.EQ:
        return cast(z3.BoolRef, p == r)
    if op is BinOp.NE:
        return cast(z3.BoolRef, p != r)
    if op is BinOp.LT:
        return cast(z3.BoolRef, p < r)
    if op is BinOp.LE:
        return cast(z3.BoolRef, p <= r)
    if op is BinOp.GT:
        return cast(z3.BoolRef, p > r)
    if op is BinOp.GE:
        return cast(z3.BoolRef, p >= r)
    raise EncodingError(f"not a comparison: {op}")
