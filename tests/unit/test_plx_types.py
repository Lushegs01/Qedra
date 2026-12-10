"""PLX type checker (M3): money never mixes currencies, names and fields exist, prev stays inside aggregates."""

from __future__ import annotations

import pytest

from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import Binding, FieldKind, FieldSpec
from qedra.core.plx.parser import parse
from qedra.core.plx.types import CheckedPolicy, PlxTypeError, check
from tests.unit.test_plx_parser import SPEC_EXAMPLES

NGN_ONLY = Binding(
    TargetKind.TOOL,
    "transfer_funds",
    {
        "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN"})),
        "to": FieldSpec(FieldKind.STR, pii=True),
        "memo": FieldSpec(FieldKind.STR, required=False),
        "urgent": FieldSpec(FieldKind.BOOL, required=False),
        "batch": FieldSpec(FieldKind.INT, required=False),
    },
)
MULTI = Binding(
    TargetKind.TOOL,
    "transfer_funds",
    {
        "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN", "USD"}), currency_field="currency"),
        "currency": FieldSpec(FieldKind.STR),
        "to": FieldSpec(FieldKind.STR, pii=True),
    },
)
TREASURY = Binding(
    TargetKind.CHAIN,
    "ethereum",
    {"amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"USDC"}))},
    accounts={"treasury": "USDC"},
)


def _check(body: str, binding: Binding = NGN_ONLY) -> CheckedPolicy:
    head = (
        f'policy p for chain "{binding.target}"'
        if binding.target_kind is TargetKind.CHAIN
        else (f'policy p for tool "{binding.target}"')
    )
    (p,) = parse(f"{head} {{\n{body}\n}}")
    return check(p, binding)


def _rejects(body: str, msg: str, binding: Binding = NGN_ONLY) -> None:
    with pytest.raises(PlxTypeError, match=msg):
        _check(body, binding)


def test_spec_examples_type_check() -> None:
    payouts, treasury = parse(SPEC_EXAMPLES)
    cp = check(payouts, NGN_ONLY)
    assert cp.max_window_seconds == 86400
    assert cp.referenced_fields == {"amount", "to"}
    assert len(cp.version) == 64
    ct = check(treasury, TREASURY)
    assert ct.max_window_seconds == 0


def test_mixed_currency_comparison_is_rejected_unless_guarded_or_converted() -> None:
    _rejects('deny "cap" when call.amount > 5_000_000 NGN', "guard it", MULTI)
    _check('deny "cap" when call.currency == "NGN" and call.amount > 5_000_000 NGN', MULTI)
    _check('deny "cap" when "USD" == call.currency and call.amount > 5_000 USD', MULTI)
    _check('deny "cap" when convert(call.amount, NGN) > 5_000_000 NGN', MULTI)
    # the guard must come first: 'and' evaluates left to right
    _rejects('deny "cap" when call.amount > 5_000_000 NGN and call.currency == "NGN"', "guard it", MULTI)
    # 'or' does not narrow
    _rejects('deny "cap" when call.currency == "NGN" or call.amount > 5_000_000 NGN', "guard it", MULTI)
    # a guard for the wrong currency is a type error, not a silent never-true rule
    _rejects('deny "cap" when call.currency == "NGN" and call.amount > 5_000 USD', "mixes NGN and USD", MULTI)
    _rejects('deny "x" when call.currency == "EUR" and call.amount > 5 EUR', "can never hold", MULTI)


def test_fixed_currency_mismatch_needs_convert() -> None:
    _rejects('deny "cap" when call.amount > 5_000 USD', "mixes NGN and USD")
    _rejects('deny "cap" when call.amount + 1 USD > 5 NGN', "mixes NGN and USD")
    _check('deny "cap" when convert(call.amount, USD) > 5_000 USD')


def test_money_does_not_mix_with_numbers() -> None:
    _rejects('deny "cap" when call.amount > 5', "cannot mix money")
    _rejects('deny "cap" when call.batch + 1 NGN > 5 NGN', "cannot mix money")


def test_aggregates_over_several_currencies_need_a_filter_or_convert() -> None:
    _rejects('deny "d" when (sum(prev.amount) over 24h) > 1 NGN', "sum over money needs one currency", MULTI)
    _check('deny "d" when (sum(prev.amount) over 24h where prev.currency == "NGN") > 1 NGN', MULTI)
    _check('deny "d" when (sum(convert(prev.amount, NGN)) over 24h) > 1 NGN', MULTI)
    _rejects('deny "d" when (sum(convert(prev.amount + 1 NGN, NGN)) over 24h) > 1 NGN', "convert a prior", MULTI)


def test_prev_only_inside_aggregates_and_no_nesting() -> None:
    _rejects('deny "d" when prev.amount > 1 NGN', "only defined inside an aggregate")
    _rejects('deny "d" when (sum(prev.amount) over 1h where (count(prev) over 1h) > 1) > 1 NGN', "cannot be nested")
    _rejects('deny "d" when (sum(call.amount) over 1h) > 1 NGN', "each prior action")
    cp = _check('deny "d" when (count(prev) over 7d where prev.to == call.to) >= 3')
    assert cp.max_window_seconds == 7 * 86400


def test_names_fields_functions() -> None:
    _rejects('deny "x" when call.amonut > 1 NGN', "has no field 'amonut'")
    _rejects('deny "x" when user.rol == "ops"', "user has no field 'rol'")
    _rejects('deny "x" when foo == 1', "unknown name 'foo'")
    _rejects('deny "x" when frob(call.to)', "unknown function 'frob'")
    _rejects('deny "x" when tx.to == "0x1"', "only available in chain policies")
    _rejects('deny "x" when balance_change(treasury) < 1 NGN', "only available in chain policies")
    _rejects('deny "x" when balance_change(reserve) < -1 USDC', "declared account", TREASURY)
    _rejects('deny "x" when post_state.balance("a")', "no method 'balance'", TREASURY)
    _check('deny "x" when not post_state.invariant("solvency")', TREASURY)
    _check('deny "x" when beneficiary(call.to).age < 24h and beneficiary(call.to).country != "NG"')
    _check('deny "x" when kyc_tier < 2 or user.kyc_tier < 2')
    _check('deny "x" when call.urgent == true and call.memo == "" and call.batch >= 3')


def test_literals_and_operators() -> None:
    _rejects('deny "x" when call.amount > 0.001 NGN', "finer than its minor unit")
    _rejects('deny "x" when call.amount > 1 XYZ', "unknown currency")
    _rejects('deny "x" when user.role in []', "empty list")
    _rejects('deny "x" when user.role in ["a", 1]', "same type")
    _rejects('deny "x" when user.role in [1, 2]', "cannot be a member")
    _rejects('deny "x" when beneficiary(call.to).age < 24', "cannot compare duration < int")
    _rejects('deny "x" when user.role < "b"', "cannot compare str < str")
    _rejects('deny "x" when call.amount', "must be a bool")
    _rejects('deny "x" when not call.to', "'not' needs a bool")
    _rejects('deny "x" when beneficiary(call.amount).age < 1h', "string id")
    _rejects('deny "x" when convert(call.amount, "NGN") > 1 NGN', "convert takes an amount and a currency")
    _check('deny "x" when -call.amount < -5 NGN and beneficiary(call.to).age - 1h < 1d')


def test_policy_must_match_binding() -> None:
    (p,) = parse('policy p for tool "other" { allow when true }')
    with pytest.raises(PlxTypeError, match="binding is for"):
        check(p, NGN_ONLY)


def test_every_problem_is_reported_in_source_order() -> None:
    with pytest.raises(PlxTypeError) as ei:
        _check('deny "a" when call.nope > 1 NGN\nallow when user.rol == "x"')
    assert [p[0].line for p in ei.value.problems] == [2, 3]
    assert "call.nope" in str(ei.value)


def test_binding_validation() -> None:
    with pytest.raises(ValueError, match="needs a currency_field"):
        FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN", "USD"}))
    with pytest.raises(KeyError, match="unknown asset"):
        FieldSpec(FieldKind.MONEY, assets=frozenset({"XYZ"}))
    with pytest.raises(ValueError, match="money fields only"):
        FieldSpec(FieldKind.STR, assets=frozenset({"NGN"}))
    with pytest.raises(ValueError, match="reserved"):
        Binding(TargetKind.TOOL, "t", {"actor": FieldSpec(FieldKind.STR)})
    with pytest.raises(ValueError, match="must be a required string field"):
        Binding(TargetKind.TOOL, "t", {
            "amount": FieldSpec(FieldKind.MONEY, assets=frozenset({"NGN", "USD"}), currency_field="cur"),
        })  # fmt: skip


def test_goal_ensure_clauses_parse_and_type_check() -> None:
    cp = _check(
        'goal "daily cap" within 4 actions\n'
        "  ensure (sum(prev.amount) over 24h where prev.to == call.to) + call.amount <= 10_000_000 NGN\n"
        'goal "prose only"\n'
        "allow when true"
    )
    g0, g1 = cp.policy.goals
    assert (g0.within, g0.ensure is not None) == (4, True)
    assert (g1.within, g1.ensure) == (10, None)  # spec 5.3 default bound; no ensure: analysed as UNKNOWN
    assert cp.max_window_seconds >= 24 * 3600  # the goal's window keeps enough history
    _rejects('goal "g" ensure call.amount\nallow when true', "bool")
    _rejects('goal "g" ensure call.amount > 5 USD\nallow when true', "mixes NGN and USD")
