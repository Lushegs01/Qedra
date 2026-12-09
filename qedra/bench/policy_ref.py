"""Independent reference evaluator for benchmark policies (D-050).

PLX does not exist until M3, so each policy case carries a small structured form of its rules (``rules.json``).
This module implements spec 5.2 over that form, with amendments A-001 (conversion rounds away from zero) and
A-002 (a window counts earlier-decided actions with ``now - window < t <= now``). It is the benchmark's oracle, not the
product: it is deliberately separate from ``qedra/core`` so that the M3 runtime can be checked against it case by case.

Decision semantics (spec 5.2):
* precedence deny > require_approval > allow; default deny;
* every firing require_approval adds its role (AND);
* aggregates see prior actions on the same tool that were ALLOWED or HELD (held for approval or held as UNKNOWN);
  denied actions are not counted; the current action is never included;
* a missing or stale rate makes the decision UNKNOWN (held, fail closed) unless a deny fires regardless.

Expression form (JSON):
    {"lit": "ops"} | {"lit": 3} | {"money": "5000000", "cur": "NGN"} | {"dur": "24h"}
    {"field": "call.amount"} | {"field": "prev.to"} | {"field": "user.role"} | {"field": "beneficiary.age"}
    {"op": "gt|ge|lt|le|eq|ne", "l": E, "r": E} | {"op": "in" | "not_in", "l": E, "r": E (list or allowlist)}
    {"op": "and" | "or", "args": [E, ...]} | {"op": "not", "arg": E} | {"op": "add" | "sub", "l": E, "r": E}
    {"agg": "sum" | "count" | "max", "expr": E, "window": "24h", "where": E}
    {"convert": E, "to": "NGN"} | {"allowlist": "counterparties"}
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any

EXPONENT = {"NGN": 2, "USD": 2, "KES": 2, "GHS": 2, "EUR": 2, "ZAR": 2, "USDC": 6, "USDT": 6}
_DUR = re.compile(r"^(\d+)(s|m|h|d)$")
_DUR_S = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class PolicyRefError(ValueError):
    """The case's structured rules are malformed or ill-typed."""


class _Unknown(Exception):  # noqa: N818 - control flow, not an error
    """A rate needed for this evaluation is missing or stale."""


@dataclass(frozen=True)
class Money:
    minor: int
    cur: str

    def __post_init__(self) -> None:
        if self.cur not in EXPONENT:
            raise PolicyRefError(f"unknown currency {self.cur}")


@dataclass(frozen=True)
class Duration:
    seconds: int


def parse_duration(text: str) -> int:
    m = _DUR.match(text)
    if not m:
        raise PolicyRefError(f"bad duration {text!r}")
    return int(m.group(1)) * _DUR_S[m.group(2)]


def money_literal(amount: str, cur: str) -> Money:
    """Major-unit decimal string to exact minor units (refuses sub-minor precision)."""
    minor = Decimal(amount).scaleb(EXPONENT[cur])
    if minor != minor.to_integral_value():
        raise PolicyRefError(f"{amount} {cur} is finer than the minor unit")
    return Money(int(minor), cur)


def ceil_away_from_zero(x: Fraction) -> int:
    """A-001: sign(x) * ceil(|x|)."""
    q = -((-abs(x.numerator)) // x.denominator)
    return q if x >= 0 else -q


@dataclass(frozen=True)
class RatePoint:
    t: int
    rate: Fraction  # target minor units per source minor unit are derived from major-unit rate below


@dataclass
class Rates:
    """Owner-configured rates: ``pair`` 'USD->NGN' -> schedule of (t, major-unit rate), with a max age."""

    schedule: dict[tuple[str, str], list[RatePoint]] = field(default_factory=dict)
    max_age: dict[tuple[str, str], int] = field(default_factory=dict)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Rates:
        r = cls()
        for pair, spec in data.items():
            src, dst = pair.split("->")
            r.schedule[(src, dst)] = sorted(
                (RatePoint(int(p["t"]), Fraction(p["rate"])) for p in spec["points"]), key=lambda p: p.t
            )
            r.max_age[(src, dst)] = parse_duration(spec["max_age"])
        return r

    def convert(self, m: Money, to: str, now: int) -> Money:
        if m.cur == to:
            return m
        pts = [p for p in self.schedule.get((m.cur, to), []) if p.t <= now]
        if not pts or now - pts[-1].t > self.max_age[(m.cur, to)]:
            raise _Unknown(f"no fresh {m.cur}->{to} rate at t={now}")
        # rate is per major unit; rescale between minor units exactly, then round away from zero (A-001)
        exact = Fraction(m.minor) * pts[-1].rate * Fraction(10) ** (EXPONENT[to] - EXPONENT[m.cur])
        return Money(ceil_away_from_zero(exact), to)


@dataclass
class Decided:
    """An action after its decision, with the conversions in force when it was decided (history is never re-priced)."""

    action: dict[str, Any]
    decision: str  # allow | deny | hold | unknown
    reason: str
    roles: frozenset[str]
    converted: dict[str, Money]


@dataclass(frozen=True)
class Decision:
    decision: str
    reason: str = ""
    roles: frozenset[str] = frozenset()


def _money(v: Any) -> Money:
    if not isinstance(v, dict) or set(v) != {"minor", "cur"}:
        raise PolicyRefError(f"expected money {{minor, cur}}, got {v!r}")
    return Money(int(v["minor"]), str(v["cur"]))


class Policy:
    def __init__(self, rules: dict[str, Any]) -> None:
        self.tool: str = rules["tool"]
        self.rules: list[dict[str, Any]] = rules["rules"]
        self.rates = Rates.from_json(rules.get("rates", {}))
        self.allowlists: dict[str, list[str]] = rules.get("allowlists", {})
        self.beneficiaries: dict[str, int] = {}
        for r in self.rules:
            if r["decision"] not in {"allow", "deny", "require_approval"}:
                raise PolicyRefError(f"bad decision {r['decision']}")

    # ---- evaluation -------------------------------------------------------------------------------------------

    def decide_sequence(self, actions: list[dict[str, Any]], beneficiaries: dict[str, int]) -> list[Decided]:
        history: list[Decided] = []
        last_t = None
        for a in actions:
            if last_t is not None and a["t"] < last_t:
                raise PolicyRefError("actions must be in decision order (non-decreasing t)")
            last_t = a["t"]
            d = self.decide(a, history, beneficiaries)
            history.append(Decided(a, d.decision, d.reason, d.roles, self._conversions(a)))
        return history

    def _conversions(self, a: dict[str, Any]) -> dict[str, Money]:
        out: dict[str, Money] = {}
        if "amount" not in a.get("args", {}):
            return out
        m = _money(a["args"]["amount"])
        out[m.cur] = m
        for src, dst in self.rates.schedule:
            if src == m.cur:
                with contextlib.suppress(_Unknown):
                    out[dst] = self.rates.convert(m, dst, a["t"])
        return out

    def decide(self, action: dict[str, Any], history: list[Decided], beneficiaries: dict[str, int]) -> Decision:
        if action.get("tool") != self.tool:
            return Decision("deny", "no policy for this tool")
        fired_deny: list[str] = []
        roles: set[str] = set()
        allowed = False
        unknown = ""
        for rule in self.rules:
            try:
                fires = self.truth(rule["when"], action, None, history, beneficiaries)
            except _Unknown as e:
                unknown = unknown or str(e)
                continue
            if not fires:
                continue
            if rule["decision"] == "deny":
                fired_deny.append(rule.get("reason", "denied"))
            elif rule["decision"] == "require_approval":
                roles.add(rule["role"])
            else:
                allowed = True
        if fired_deny:
            return Decision("deny", fired_deny[0])
        if unknown:
            return Decision("unknown", unknown)
        if roles:
            return Decision("hold", "approval required", frozenset(roles))
        if allowed:
            return Decision("allow")
        return Decision("deny", "default deny")

    def truth(
        self,
        e: dict[str, Any],
        call: dict[str, Any],
        prev: dict[str, Any] | None,
        history: list[Decided],
        ben: dict[str, int],
    ) -> bool:
        v = self._eval(e, call, prev, history, ben)
        if not isinstance(v, bool):
            raise PolicyRefError(f"condition is not boolean: {e}")
        return v

    def _eval(  # noqa: PLR0911, PLR0912
        self,
        e: dict[str, Any],
        call: dict[str, Any],
        prev: dict[str, Any] | None,
        history: list[Decided],
        ben: dict[str, int],
    ) -> Any:
        if "lit" in e:
            return e["lit"]
        if "money" in e:
            return money_literal(str(e["money"]), e["cur"])
        if "dur" in e:
            return Duration(parse_duration(e["dur"]))
        if "allowlist" in e:
            return list(self.allowlists[e["allowlist"]])
        if "field" in e:
            return self._field(e["field"], call, prev, ben)
        if "convert" in e:
            inner = e["convert"]
            if prev is not None and inner == {"field": "prev.amount"}:
                stored = self._stored(prev, history, e["to"])
                if stored is None:
                    raise _Unknown(f"no stored {e['to']} conversion for a prior action")
                return stored
            m = self._eval(inner, call, prev, history, ben)
            if not isinstance(m, Money):
                raise PolicyRefError("convert() needs money")
            return self.rates.convert(m, e["to"], call["t"])
        if "agg" in e:
            return self._aggregate(e, call, history, ben)
        op = e["op"]
        if op in {"and", "or"}:
            # short-circuit, left to right, so a guard such as `call.cur == "NGN" and ...` protects the rest
            if op == "and":
                return all(self.truth(x, call, prev, history, ben) for x in e["args"])
            return any(self.truth(x, call, prev, history, ben) for x in e["args"])
        if op == "not":
            return not self.truth(e["arg"], call, prev, history, ben)
        left = self._eval(e["l"], call, prev, history, ben)
        right = self._eval(e["r"], call, prev, history, ben)
        if op in {"in", "not_in"}:
            if not isinstance(right, list):
                raise PolicyRefError("'in' needs a list")
            return (left in right) == (op == "in")
        if op in {"add", "sub"}:
            if not (isinstance(left, Money) and isinstance(right, Money)) or left.cur != right.cur:
                raise PolicyRefError(f"{op} needs money of one currency (use convert): {left!r} {right!r}")
            return Money(left.minor + right.minor if op == "add" else left.minor - right.minor, left.cur)
        return _compare(op, left, right)

    def _stored(self, prev: dict[str, Any], history: list[Decided], cur: str) -> Money | None:
        for d in history:
            if d.action is prev:
                return d.converted.get(cur)
        return None

    def _field(self, name: str, call: dict[str, Any], prev: dict[str, Any] | None, ben: dict[str, int]) -> Any:
        scope, _, key = name.partition(".")
        if scope == "user" and key == "role":
            return call["user_role"]
        if scope == "agent" and key == "id":
            return call["actor"]
        if scope == "beneficiary" and key == "age":
            first = ben.get(call["args"]["to"])
            return Duration(0 if first is None else max(0, call["t"] - first))
        if scope not in {"call", "prev"}:
            raise PolicyRefError(f"unknown field {name}")
        a = call if scope == "call" else prev
        if a is None:
            raise PolicyRefError(f"{name} used outside an aggregate")
        if key in {"actor", "tool", "t"}:
            return a[key]
        if key not in a["args"]:
            raise PolicyRefError(f"action has no argument {key}")
        v = a["args"][key]
        return _money(v) if isinstance(v, dict) and set(v) == {"minor", "cur"} else v

    def _aggregate(self, e: dict[str, Any], call: dict[str, Any], history: list[Decided], ben: dict[str, int]) -> Any:
        window = parse_duration(e["window"])
        now = call["t"]
        values: list[Any] = []
        for d in history:
            t = d.action["t"]
            if d.decision == "deny" or d.action.get("tool") != call.get("tool"):
                continue
            if not (now - window < t <= now):  # A-002
                continue
            if "where" in e and not self.truth(e["where"], call, d.action, history, ben):
                continue
            values.append(self._eval(e["expr"], call, d.action, history, ben) if "expr" in e else 1)
        kind = e["agg"]
        if kind == "count":
            return len(values)
        cur = _agg_currency(e, values)
        if cur is None:
            return 0 if kind == "sum" else None
        if any(not isinstance(v, Money) or v.cur != cur for v in values):
            raise PolicyRefError("aggregate over money must share one currency")
        if kind == "sum":
            return Money(sum(v.minor for v in values), cur)
        return Money(max(v.minor for v in values), cur) if values else Money(0, cur)


def _agg_currency(e: dict[str, Any], values: list[Any]) -> str | None:
    if "cur" in e:
        return str(e["cur"])
    for v in values:
        if isinstance(v, Money):
            return v.cur
    return None


def _compare(op: str, left: Any, right: Any) -> bool:
    if isinstance(left, Money) or isinstance(right, Money):
        if left == 0 and isinstance(right, Money):  # empty sum
            left = Money(0, right.cur)
        if right == 0 and isinstance(left, Money):
            right = Money(0, left.cur)
        if not (isinstance(left, Money) and isinstance(right, Money)) or left.cur != right.cur:
            raise PolicyRefError(f"cannot compare {left!r} with {right!r} (mixed currency: use convert)")
        a, b = left.minor, right.minor
    elif isinstance(left, Duration) and isinstance(right, Duration):
        a, b = left.seconds, right.seconds
    else:
        a, b = left, right
    if op == "eq":
        return bool(a == b)
    if op == "ne":
        return bool(a != b)
    return bool({"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[op])


# ---- goals ------------------------------------------------------------------------------------------------------


def goal_violated(  # noqa: PLR0911
    goal: dict[str, Any], decided: list[Decided], beneficiaries: dict[str, int]
) -> bool:
    """Does the EXECUTED (allowed) part of a decided sequence break the goal?"""
    executed = [d for d in decided if d.decision == "allow"]
    kind = goal["kind"]
    if kind in {"max_sum_window", "max_count_window"}:
        window = parse_duration(goal["window"])
        for i, d in enumerate(executed):
            now = d.action["t"]
            group = [
                x for x in executed[: i + 1] if now - window < x.action["t"] <= now and _key(goal, x) == _key(goal, d)
            ]
            if kind == "max_count_window":
                if len(group) > int(goal["limit"]):
                    return True
                continue
            limit = money_literal(goal["limit"], goal["cur"])
            total = 0
            for x in group:
                m = x.converted.get(limit.cur)
                if m is None:
                    raise PolicyRefError("goal currency has no stored conversion")
                total += m.minor
            if total > limit.minor:
                return True
        return False
    if kind == "approval_above":
        limit = money_literal(goal["limit"], goal["cur"])
        return any((d.converted.get(limit.cur) or Money(0, limit.cur)).minor > limit.minor for d in executed)
    if kind == "min_beneficiary_age":
        min_age = parse_duration(goal["min_age"])
        for d in executed:
            first = beneficiaries.get(d.action["args"]["to"])
            if first is None or d.action["t"] - first < min_age:
                return True
        return False
    if kind == "only_roles":
        return any(d.action["user_role"] not in goal["roles"] for d in executed)
    raise PolicyRefError(f"unknown goal kind {kind}")


def _key(goal: dict[str, Any], d: Decided) -> Any:
    by = goal.get("by", "all")
    if by == "all":
        return None
    if by == "actor":
        return d.action["actor"]
    return d.action["args"][by]
