"""PLX parser (M3): both Section 5.2 examples, precedence, literals, and precise syntax errors."""

from __future__ import annotations

from decimal import Decimal

import pytest

from qedra.core.plx.ast import (
    AggKind,
    Aggregate,
    Attr,
    Binary,
    BinOp,
    CurrencyRef,
    DurationLit,
    FuncCall,
    IntLit,
    ListLit,
    MethodCall,
    MoneyLit,
    Name,
    Not,
    RuleKind,
    StrLit,
    TargetKind,
)
from qedra.core.plx.parser import DEFAULT_GOAL_BOUND, PlxSyntaxError, parse, parse_one

SPEC_EXAMPLES = """\
policy payouts for tool "transfer_funds" {
  deny "over hard cap" when call.amount > 5_000_000 NGN
  require_approval("finance_lead") when call.amount > 1_000_000 NGN
  deny "new beneficiary" when beneficiary(call.to).age < 24h
  deny "daily limit" when (sum(prev.amount) over 24h where prev.actor == call.actor) + call.amount > 10_000_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}

policy treasury for chain "ethereum" {
  deny "breaks solvency" when not post_state.invariant("solvency")
  deny "treasury drain" when balance_change(treasury) < -100_000 USDC
  require_approval("cfo") when tx.to not in allowlist("counterparties")
  allow when agent.id == "treasury-bot"
}
"""


def _when(src: str) -> object:
    return parse_one(f'policy p for tool "t" {{ allow when {src} }}').rules[0].when


def test_spec_examples_parse() -> None:
    payouts, treasury = parse(SPEC_EXAMPLES)
    assert (payouts.name, payouts.target_kind, payouts.target) == ("payouts", TargetKind.TOOL, "transfer_funds")
    assert [r.kind for r in payouts.rules] == [
        RuleKind.DENY, RuleKind.REQUIRE_APPROVAL, RuleKind.DENY, RuleKind.DENY, RuleKind.ALLOW,
    ]  # fmt: skip
    assert [r.reason or r.role for r in payouts.rules[:4]] == [
        "over hard cap", "finance_lead", "new beneficiary", "daily limit",
    ]  # fmt: skip
    assert payouts.rules[0].text == 'deny "over hard cap" when call.amount > 5_000_000 NGN'
    assert payouts.rules[0].span.line == 2
    assert not payouts.allow_self_approval

    daily = payouts.rules[3].when
    assert isinstance(daily, Binary)
    assert daily.op is BinOp.GT
    assert daily.right == MoneyLit(Decimal(10_000_000), "NGN", daily.right.span)
    total = daily.left
    assert isinstance(total, Binary)
    assert total.op is BinOp.ADD
    agg = total.left
    assert isinstance(agg, Aggregate)
    assert agg.kind is AggKind.SUM
    assert agg.window_seconds == 86400
    assert isinstance(agg.where, Binary)
    assert agg.where.op is BinOp.EQ

    assert (treasury.target_kind, treasury.target) == (TargetKind.CHAIN, "ethereum")
    solv = treasury.rules[0].when
    assert isinstance(solv, Not)
    assert isinstance(solv.operand, MethodCall)
    assert solv.operand.method == "invariant"
    drain = treasury.rules[1].when
    assert isinstance(drain, Binary)
    assert isinstance(drain.left, FuncCall)
    assert drain.left.func == "balance_change"
    assert drain.right == MoneyLit(Decimal(-100_000), "USDC", drain.right.span)
    cfo = treasury.rules[2].when
    assert isinstance(cfo, Binary)
    assert cfo.op is BinOp.NOT_IN
    assert isinstance(cfo.right, FuncCall)


def test_precedence_or_and_not_comparison() -> None:
    e = _when("not a == 1 or b == 2 and c == 3")
    assert isinstance(e, Binary)
    assert e.op is BinOp.OR
    assert isinstance(e.left, Not)
    assert isinstance(e.left.operand, Binary)
    assert e.left.operand.op is BinOp.EQ
    assert isinstance(e.right, Binary)
    assert e.right.op is BinOp.AND


def test_additive_is_left_associative_and_binds_tighter_than_comparison() -> None:
    e = _when("call.amount - 1 NGN + 2 NGN > 3 NGN")
    assert isinstance(e, Binary)
    assert e.op is BinOp.GT
    assert isinstance(e.left, Binary)
    assert e.left.op is BinOp.ADD
    assert isinstance(e.left.left, Binary)
    assert e.left.left.op is BinOp.SUB


def test_literals() -> None:
    assert isinstance(_when("x == 12.50 USD"), Binary)
    e = _when("x == 12.50 USD")
    assert isinstance(e, Binary)
    assert e.right == MoneyLit(Decimal("12.50"), "USD", e.right.span)
    for text, secs in [("90s", 90), ("30m", 1800), ("24h", 86400), ("7d", 604800), ("1_000s", 1000)]:
        d = _when(f"x < {text}")
        assert isinstance(d, Binary)
        assert isinstance(d.right, DurationLit)
        assert d.right.seconds == secs
    lst = _when('x in ["a", "b\\"c"]')
    assert isinstance(lst, Binary)
    assert isinstance(lst.right, ListLit)
    assert [i.value for i in lst.right.items if isinstance(i, StrLit)] == ["a", 'b"c']
    n = _when("x >= -3")
    assert isinstance(n, Binary)
    assert n.right == IntLit(-3, n.right.span)


def test_convert_takes_a_bare_currency() -> None:
    e = _when("convert(call.amount, NGN) > 1 NGN")
    assert isinstance(e, Binary)
    assert isinstance(e.left, FuncCall)
    assert isinstance(e.left.args[1], CurrencyRef)
    assert e.left.args[1].code == "NGN"


def test_count_and_where() -> None:
    e = _when("(count(prev) over 1h where prev.to == call.to) >= 3")
    assert isinstance(e, Binary)
    assert isinstance(e.left, Aggregate)
    assert e.left.kind is AggKind.COUNT
    assert e.left.expr is None
    assert e.left.window_seconds == 3600
    with pytest.raises(PlxSyntaxError, match="count takes 'prev'"):
        _when("count(prev.amount) over 1h > 1")


def test_attribute_chain_and_names() -> None:
    e = _when("beneficiary(call.to).age < 1h")
    assert isinstance(e, Binary)
    assert isinstance(e.left, Attr)
    assert e.left.name == "age"
    fn = e.left.obj
    assert isinstance(fn, FuncCall)
    assert fn.func == "beneficiary"
    arg = fn.args[0]
    assert isinstance(arg, Attr)
    assert arg.name == "to"
    assert isinstance(arg.obj, Name)
    assert arg.obj.id == "call"


def test_goals_and_self_approval() -> None:
    p = parse_one(
        'policy p for tool "t" {\n goal "a" within 12 actions\n goal "b"\n allow_self_approval\n allow when true\n}'
    )
    assert [(g.text, g.within) for g in p.goals] == [("a", 12), ("b", DEFAULT_GOAL_BOUND)]
    assert p.allow_self_approval


def test_comments_are_ignored() -> None:
    p = parse_one('// header\npolicy p for tool "t" { // trailing\n  allow when true // why\n}\n')
    assert len(p.rules) == 1


@pytest.mark.parametrize(
    ("src", "line", "col", "msg"),
    [
        ('policy p for tool "t" {\n  deny when x\n}', 2, 8, "expected a quoted deny reason"),
        ('policy p for tool "t" {\n  allow when a == b == c\n}', 2, 21, "comparisons do not chain"),
        ('policy p for tool "t" {\n  allow when x > 1.5\n}', 2, 18, "needs a currency"),
        ('policy p for tool "t" {\n  allow when x > NGN\n}', 2, 18, "must follow an amount"),
        ('policy p for tool "t" {\n  allow when sum(prev.amount) > 1 NGN\n}', 2, 31, "'over'"),
        ('policy p for tool "t" {\n  allow when x\n', 3, 1, "expected '}'"),
        ('policy p for tool "t" {\n  allow when x ~ y\n}', 2, 16, "unexpected character"),
        ('policy p for tool "t" {\n  goal "g" within 0 actions\n}', 2, 19, "positive integer"),
        ('policy p for tool "" { allow when true }', 1, 22, "must not be empty"),
        ("", 1, 1, "expected 'policy'"),
        ('policy p for tool "t" {\n  allow when x > 1__0\n}', 2, 18, "malformed number"),
        ('policy p for tool "t" {\n  frobnicate when x\n}', 2, 3, "expected a rule"),
    ],
)
def test_syntax_errors_point_at_the_problem(src: str, line: int, col: int, msg: str) -> None:
    with pytest.raises(PlxSyntaxError, match=msg) as ei:
        parse(src)
    assert (ei.value.line, ei.value.column) == (line, col)
    if src:
        assert "^" in str(ei.value)


def test_parse_one_requires_exactly_one() -> None:
    with pytest.raises(PlxSyntaxError, match="exactly one"):
        parse_one(SPEC_EXAMPLES)
