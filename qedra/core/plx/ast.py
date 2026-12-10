"""PLX abstract syntax tree (spec Section 5.2). Grammar: docs/PLX.md.

Nodes are frozen dataclasses so a parsed policy can be shared by many concurrent decisions. Every node carries the
source span of its first token, so a decision can point at the exact rule text that fired.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum


@dataclass(frozen=True, slots=True)
class Span:
    line: int
    column: int


class BinOp(StrEnum):
    AND = "and"
    OR = "or"
    EQ = "=="
    NE = "!="
    LT = "<"
    LE = "<="
    GT = ">"
    GE = ">="
    IN = "in"
    NOT_IN = "not in"
    ADD = "+"
    SUB = "-"


COMPARISONS = frozenset({BinOp.EQ, BinOp.NE, BinOp.LT, BinOp.LE, BinOp.GT, BinOp.GE})


class AggKind(StrEnum):
    SUM = "sum"
    COUNT = "count"
    MAX = "max"


@dataclass(frozen=True, slots=True)
class BoolLit:
    value: bool
    span: Span


@dataclass(frozen=True, slots=True)
class IntLit:
    value: int
    span: Span


@dataclass(frozen=True, slots=True)
class StrLit:
    value: str
    span: Span


@dataclass(frozen=True, slots=True)
class MoneyLit:
    amount: Decimal  # major units, exact; negative allowed (``-100_000 USDC``)
    asset: str
    span: Span


@dataclass(frozen=True, slots=True)
class DurationLit:
    seconds: int
    text: str
    span: Span


@dataclass(frozen=True, slots=True)
class CurrencyRef:
    """A bare currency code, only valid as the second argument of ``convert``."""

    code: str
    span: Span


@dataclass(frozen=True, slots=True)
class ListLit:
    items: tuple[Expr, ...]
    span: Span


@dataclass(frozen=True, slots=True)
class Name:
    """A root name: call, prev, user, agent, tx, post_state, treasury, kyc_tier."""

    id: str
    span: Span


@dataclass(frozen=True, slots=True)
class Attr:
    obj: Expr
    name: str
    span: Span


@dataclass(frozen=True, slots=True)
class FuncCall:
    """``beneficiary(x)``, ``convert(x, NGN)``, ``allowlist("name")``, ``balance_change(treasury)``."""

    func: str
    args: tuple[Expr, ...]
    span: Span


@dataclass(frozen=True, slots=True)
class MethodCall:
    """``post_state.invariant("solvency")``."""

    obj: Expr
    method: str
    args: tuple[Expr, ...]
    span: Span


@dataclass(frozen=True, slots=True)
class Aggregate:
    kind: AggKind
    expr: Expr | None  # None only for ``count(prev)``
    window_seconds: int
    window_text: str
    where: Expr | None
    span: Span


@dataclass(frozen=True, slots=True)
class Not:
    operand: Expr
    span: Span


@dataclass(frozen=True, slots=True)
class Neg:
    operand: Expr
    span: Span


@dataclass(frozen=True, slots=True)
class Binary:
    op: BinOp
    left: Expr
    right: Expr
    span: Span


type Expr = (
    BoolLit
    | IntLit
    | StrLit
    | MoneyLit
    | DurationLit
    | CurrencyRef
    | ListLit
    | Name
    | Attr
    | FuncCall
    | MethodCall
    | Aggregate
    | Not
    | Neg
    | Binary
)


class RuleKind(StrEnum):
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"
    ALLOW = "allow"


@dataclass(frozen=True, slots=True)
class Rule:
    index: int  # declaration order; reported, never used to decide (spec 5.2)
    kind: RuleKind
    when: Expr
    text: str  # the rule's source text, for audit records
    span: Span
    reason: str | None = None  # deny
    role: str | None = None  # require_approval


@dataclass(frozen=True, slots=True)
class Goal:
    """``goal "<text>" [within N actions] [ensure <expr>]`` (spec 5.3; ``ensure`` is the machine form, D-067).

    ``ensure`` must hold for every executed (allowed) action, read as ``call``, with ``prev`` ranging over the actions
    executed before it. A goal without ``ensure`` is prose only: analysis reports it as not machine-checkable.
    """

    text: str
    within: int  # action bound for loophole search (spec 5.3; default 10)
    span: Span
    ensure: Expr | None = None


class TargetKind(StrEnum):
    TOOL = "tool"
    CHAIN = "chain"


@dataclass(frozen=True, slots=True)
class Policy:
    name: str
    target_kind: TargetKind
    target: str  # tool name or chain name
    rules: tuple[Rule, ...]
    goals: tuple[Goal, ...]
    span: Span
    allow_self_approval: bool = False  # maker-checker is on unless a policy relaxes it explicitly
    source: str = field(default="", compare=False)
