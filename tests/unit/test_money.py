"""Money property tests (M0 gate)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from qedra.core.models.money import (
    Asset,
    AssetKind,
    CurrencyMismatchError,
    FloatRejectedError,
    InexactAmountError,
    Money,
    MoneyError,
    Rate,
    RateMismatchError,
    StaleRateError,
    asset,
    ceil_away_from_zero,
    convert,
    convert_minor_units,
    convert_with_record,
)

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
codes = st.sampled_from(["NGN", "USD", "UGX", "KWD", "USDC", "ETH", "JPY"])
minor = st.integers(min_value=-(10**30), max_value=10**30)
rates = st.fractions(min_value=Fraction(1, 10**9), max_value=Fraction(10**9)).filter(lambda f: f > 0)


@st.composite
def money(draw: st.DrawFn, code: str | None = None) -> Money:
    return Money.from_minor(draw(minor), code or draw(codes))


# ---- construction & parsing --------------------------------------------------------------------


def test_of_parses_exactly() -> None:
    assert Money.of("5_000_000", "NGN").minor == 500_000_000
    assert Money.of("0.01", "NGN").minor == 1
    assert Money.of(Decimal("1.5"), "USDC").minor == 1_500_000
    assert Money.of("1", "ETH").minor == 10**18
    assert Money.of(7, "UGX").minor == 7


@pytest.mark.parametrize("bad", [0.1, 1.0, True, False])
def test_floats_and_bools_rejected_everywhere(bad: object) -> None:
    with pytest.raises(FloatRejectedError):
        Money.of(bad, "NGN")  # type: ignore[arg-type]
    with pytest.raises((FloatRejectedError, ValueError)):
        Money.from_minor(bad, "NGN")  # type: ignore[arg-type]
    m = Money.of("1", "NGN")
    with pytest.raises((FloatRejectedError, TypeError)):
        _ = m * bad
    with pytest.raises((FloatRejectedError, TypeError)):
        _ = m + bad


def test_pydantic_strict_rejects_float_minor() -> None:
    with pytest.raises(ValueError, match="int"):
        Money(minor=1.0, asset=asset("NGN"))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="int"):
        Money.model_validate({"minor": "100", "asset": asset("NGN").model_dump()})


def test_inexact_amounts_rejected() -> None:
    with pytest.raises(InexactAmountError):
        Money.of("0.001", "NGN")
    with pytest.raises(InexactAmountError):
        Money.of("1.5", "UGX")  # UGX has no minor unit
    with pytest.raises(MoneyError):
        Money.of("NaN", "NGN")
    with pytest.raises(MoneyError):
        Money.of("Infinity", "NGN")
    with pytest.raises(MoneyError):
        Money.of("abc", "NGN")


def test_unknown_asset() -> None:
    with pytest.raises(KeyError):
        Money.of("1", "XYZ")


@given(money())
def test_decimal_round_trip(m: Money) -> None:
    assert Money.of(m.to_decimal(), m.asset) == m
    assert Money.of(str(m).split()[0], m.asset) == m


@given(money())
def test_json_round_trip(m: Money) -> None:
    assert Money.model_validate_json(m.model_dump_json()) == m


# ---- arithmetic ----------------------------------------------------------------------------------


@given(money("NGN"), money("NGN"), money("NGN"))
def test_add_assoc_comm(a: Money, b: Money, c: Money) -> None:
    assert (a + b) + c == a + (b + c)
    assert a + b == b + a
    assert a + Money.zero("NGN") == a
    assert (a + b) - b == a
    assert a + (-a) == Money.zero("NGN")


@given(money("USD"), st.integers(-1000, 1000))
def test_mul_is_repeated_add(a: Money, k: int) -> None:
    acc = Money.zero("USD")
    for _ in range(abs(k)):
        acc = acc + a
    assert a * k == (acc if k >= 0 else -acc)
    assert k * a == a * k


@given(money("NGN"), money("NGN"))
def test_ordering_total_within_asset(a: Money, b: Money) -> None:
    assert (a < b) + (a == b) + (a > b) == 1
    assert (a <= b) == (not a > b)


@given(money(), money())
def test_cross_currency_ops_raise(a: Money, b: Money) -> None:
    assume(a.asset != b.asset)
    for op in (
        lambda: a + b,
        lambda: a - b,
        lambda: a < b,
        lambda: a <= b,
        lambda: a > b,
        lambda: a >= b,
    ):
        with pytest.raises(CurrencyMismatchError):
            op()
    # Equality across assets is never True (it does not raise; it is simply a different value).
    assert a != b


def test_same_code_different_decimals_is_different_asset() -> None:
    usdc18 = Asset(code="USDC", decimals=18, kind=AssetKind.TOKEN, chain_id=56)
    with pytest.raises(CurrencyMismatchError):
        _ = Money.from_minor(1, usdc18) + Money.from_minor(1, "USDC")


# ---- conversion: exact, then round magnitude up ----------------------------------------------------


@given(st.fractions(min_value=-(10**12), max_value=10**12))
def test_ceil_away_from_zero(x: Fraction) -> None:
    n = ceil_away_from_zero(x)
    assert abs(n) >= abs(x)
    assert abs(n) - abs(x) < 1
    if x.denominator == 1:
        assert n == x


@given(minor, st.integers(0, 18), st.integers(0, 18), rates)
def test_convert_minor_units_never_understates(m: int, fd: int, td: int, r: Fraction) -> None:
    out = convert_minor_units(m, fd, td, r)
    exact = Fraction(m, 10**fd) * r * 10**td
    assert abs(out) >= abs(exact)
    assert abs(out) - abs(exact) < 1
    assert (out > 0) == (exact > 0) or exact == 0 or abs(out) == 1


@given(st.integers(0, 10**20), st.integers(0, 10**20), rates)
def test_convert_monotonic(a: int, b: int, r: Fraction) -> None:
    lo, hi = sorted((a, b))
    assert convert_minor_units(lo, 2, 6, r) <= convert_minor_units(hi, 2, 6, r)


def _rate(base: str, quote: str, value: str, as_of: datetime = NOW) -> Rate:
    return Rate(
        base=asset(base),
        quote=asset(quote),
        value=value,  # type: ignore[arg-type]
        as_of=as_of,
        max_age=timedelta(minutes=15),
    )


def test_convert_known_values() -> None:
    r = _rate("USD", "NGN", "1532.17")
    assert convert(Money.of("1", "USD"), r, NOW) == Money.of("1532.17", "NGN")
    # 0.01 USD * 1532.17 = 15.3217 NGN -> rounds UP to 15.33
    assert convert(Money.of("0.01", "USD"), r, NOW) == Money.of("15.33", "NGN")
    back = _rate("NGN", "USD", "1/1532.17".replace("1/1532.17", "100/153217"))
    # 1 NGN = 0.000652668... USD -> 0.01 USD (rounded up, never 0)
    assert convert(Money.of("1", "NGN"), back, NOW) == Money.of("0.01", "USD")
    # negative amounts round away from zero (bigger outflow), never toward it
    assert convert(Money.of("-0.01", "USD"), r, NOW) == Money.of("-15.33", "NGN")


def test_rate_rejects_float_and_nonpositive() -> None:
    with pytest.raises(ValueError, match="float"):
        _rate("USD", "NGN", 1532.17)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="positive"):
        _rate("USD", "NGN", "0")
    with pytest.raises(ValueError, match="aware"):
        _rate("USD", "NGN", "1", as_of=datetime(2026, 1, 1))  # noqa: DTZ001


def test_stale_and_future_rates_fail() -> None:
    old = _rate("USD", "NGN", "1500", as_of=NOW - timedelta(minutes=16))
    with pytest.raises(StaleRateError):
        convert(Money.of("1", "USD"), old, NOW)
    edge = _rate("USD", "NGN", "1500", as_of=NOW - timedelta(minutes=15))
    assert convert(Money.of("1", "USD"), edge, NOW).minor == 150_000
    future = _rate("USD", "NGN", "1500", as_of=NOW + timedelta(seconds=1))
    with pytest.raises(StaleRateError):
        convert(Money.of("1", "USD"), future, NOW)


def test_rate_asset_mismatch() -> None:
    with pytest.raises(RateMismatchError):
        convert(Money.of("1", "EUR"), _rate("USD", "NGN", "1500"), NOW)


def test_rate_serialises_exactly() -> None:
    r = _rate("USD", "NGN", "1532.17")
    again = Rate.model_validate_json(r.model_dump_json())
    assert again.value == Fraction(153217, 100)


def test_large_amounts_beyond_decimal_context_are_exact() -> None:
    """Regression: Decimal.scaleb rounded to 28 significant digits."""
    m = Money.from_minor(10**28 + 1, "NGN")
    assert Money.of(m.to_decimal(), "NGN") == m
    assert str(m) == "100000000000000000000000000.01 NGN"
    big_wei = Money.of("123456789012345678901.123456789012345678", "ETH")
    assert big_wei.minor == 123456789012345678901123456789012345678


# ---- A-001: sign(x) * ceil(|x|), not ceil(x), not half-away-from-zero ---------------------------------


@pytest.mark.parametrize(
    ("exact", "expected"),
    [
        (Fraction("-15.3217"), -16),  # any remainder moves away from zero
        (Fraction("-15.325"), -16),
        (Fraction("-15.5"), -16),
        (Fraction("-15.0001"), -16),
        (Fraction("15.0001"), 16),
        (Fraction("-15"), -15),
        (Fraction(0), 0),
    ],
)
def test_away_from_zero_table(exact: Fraction, expected: int) -> None:
    assert ceil_away_from_zero(exact) == expected


@given(st.fractions(min_value=-(10**12), max_value=10**12))
def test_matches_sign_times_ceil_abs(x: Fraction) -> None:
    """The exact formula the Z3 encoding must use."""
    import math  # noqa: PLC0415

    sign = (x > 0) - (x < 0)
    assert ceil_away_from_zero(x) == sign * math.ceil(abs(x))
    if x < 0 and x.denominator != 1:
        assert ceil_away_from_zero(x) != math.ceil(x)  # ceil(x) would be WRONG for every negative non-integer


def test_documented_naira_examples() -> None:
    usd_ngn = _rate("USD", "NGN", "1532.17")
    # -0.01 USD -> exact -15.3217 NGN -> -15.33 NGN
    assert convert(Money.of("-0.01", "USD"), usd_ngn, NOW) == Money.of("-15.33", "NGN")
    half = _rate("USD", "NGN", "1532.5")
    # -0.01 USD -> exact -15.325 NGN -> -15.33 NGN (ceil(x) would give -15.32)
    assert convert(Money.of("-0.01", "USD"), half, NOW) == Money.of("-15.33", "NGN")


def test_chained_conversion_rounds_each_step() -> None:
    """D-020: rounding at every hop is intentional; magnitude never shrinks."""
    usd_ngn = _rate("USD", "NGN", "1532.17")
    ngn_usdc = _rate("NGN", "USDC", "100/153217")  # exactly 1/1532.17
    start = Money.of("0.01", "USD")
    hop = convert(Money.of("0.01", "USD"), usd_ngn, NOW)  # 15.33 NGN (exact 15.3217)
    back = convert(hop, ngn_usdc, NOW)
    assert back.minor >= start.minor * 10**4  # USDC has 6 dp vs USD 2 dp
    assert back == Money.of("0.010006", "USDC")


def test_conversion_record_keeps_rounded_canonical_and_exact_debug() -> None:
    rec = convert_with_record(Money.of("0.01", "USD"), _rate("USD", "NGN", "1532.17"), NOW)
    assert rec.amount == Money.of("15.33", "NGN")
    assert rec.exact == Fraction("15.3217") * 100  # in NGN minor units
    assert rec.model_dump(mode="json")["exact"] == "153217/100"
