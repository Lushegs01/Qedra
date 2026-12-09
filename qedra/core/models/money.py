"""Money, assets and exchange rates.

Rules enforced here (Section 2, rule 5 and Section 5.2):

* Amounts are integers in minor units (kobo, cents, wei, USDC base units). Floats and bools are rejected
  everywhere, including when parsing a major-unit amount.
* Arithmetic and comparison across different assets raise :class:`CurrencyMismatchError`. The only way to change
  asset is :func:`convert`, using an exact rational :class:`Rate`.
* Conversion is exact, then rounded *away from zero* (``sign(x)*ceil(|x|)``) to the target minor unit, so the
  magnitude of a converted amount is never under-stated (a limit can only trip earlier, never later). See
  DECISIONS.md D-004 and docs/SPEC_AMENDMENTS.md A-001.
* A rate older than its ``max_age`` (or from the future) is stale: :class:`StaleRateError`. Callers in Guard map
  that to UNKNOWN / HOLD (fail closed).

:func:`convert_minor_units` is the single, pure definition of conversion. The Z3 analyser (M4) must encode exactly
this function; the differential tests in ``tests/unit/test_money.py`` pin its behaviour.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from fractions import Fraction
from typing import Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_serializer,
    field_validator,
    model_validator,
)

_CODE_RE = re.compile(r"^[A-Z][A-Z0-9]{1,11}$")
MAX_DECIMALS = 36


class MoneyError(ValueError):
    """Base class for money errors."""


class CurrencyMismatchError(MoneyError):
    """Two amounts in different assets were combined or compared."""


class InexactAmountError(MoneyError):
    """A major-unit amount has more fractional digits than the asset supports."""


class FloatRejectedError(MoneyError, TypeError):
    """A float (or bool) was supplied where money is expected."""


class StaleRateError(MoneyError):
    """A rate is older than its max_age, or dated in the future, at decision time."""


class RateMismatchError(MoneyError):
    """A rate was applied to an amount whose asset is not the rate's base."""


class AssetKind(StrEnum):
    FIAT = "fiat"
    TOKEN = "token"  # noqa: S105 - asset kind, not a credential


class Asset(BaseModel):
    """A currency (ISO 4217) or a token, with the number of decimals of its minor unit."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    decimals: StrictInt = Field(ge=0, le=MAX_DECIMALS)
    kind: AssetKind
    chain_id: StrictInt | None = None
    address: str | None = None

    @field_validator("code")
    @classmethod
    def _code_shape(cls, v: str) -> str:
        if not _CODE_RE.match(v):
            raise ValueError(f"asset code must match {_CODE_RE.pattern}: {v!r}")
        return v

    @model_validator(mode="after")
    def _token_fields(self) -> Self:
        if self.kind is AssetKind.FIAT and (self.chain_id is not None or self.address is not None):
            raise ValueError("fiat assets have no chain_id/address")
        return self

    @property
    def scale(self) -> int:
        scale: int = 10**self.decimals
        return scale

    def __str__(self) -> str:
        return self.code


def _fiat(code: str, decimals: int) -> Asset:
    return Asset(code=code, decimals=decimals, kind=AssetKind.FIAT)


def _token(code: str, decimals: int) -> Asset:
    return Asset(code=code, decimals=decimals, kind=AssetKind.TOKEN)


# Minor-unit exponents from ISO 4217 (checked against the ISO 4217 list; see DECISIONS.md D-005).
# Tokens are chain-agnostic defaults; a chain-specific deployment is registered with chain_id/address.
_REGISTRY: dict[str, Asset] = {
    a.code: a
    for a in (
        _fiat("NGN", 2),
        _fiat("USD", 2),
        _fiat("EUR", 2),
        _fiat("GBP", 2),
        _fiat("KES", 2),
        _fiat("GHS", 2),
        _fiat("ZAR", 2),
        _fiat("EGP", 2),
        _fiat("MAD", 2),
        _fiat("TZS", 2),
        _fiat("UGX", 0),
        _fiat("RWF", 0),
        _fiat("XOF", 0),
        _fiat("XAF", 0),
        _fiat("JPY", 0),
        _fiat("BHD", 3),
        _fiat("KWD", 3),
        _token("USDC", 6),
        _token("USDT", 6),
        _token("DAI", 18),
        _token("ETH", 18),
        _token("WETH", 18),
    )
}


def asset(code: str) -> Asset:
    """Look up a registered asset by code. Unknown codes raise ``KeyError``."""
    try:
        return _REGISTRY[code]
    except KeyError:
        raise KeyError(f"unknown asset {code!r}; register it with register_asset()") from None


def register_asset(a: Asset) -> Asset:
    """Register an asset. Re-registering a code with different properties is an error."""
    existing = _REGISTRY.get(a.code)
    if existing is not None and existing != a:
        raise ValueError(f"asset {a.code} already registered with different properties")
    _REGISTRY[a.code] = a
    return a


def _reject_float(value: object) -> None:
    if isinstance(value, bool | float):
        raise FloatRejectedError(f"money must not be a {type(value).__name__}: {value!r}")


def to_decimal_exact(value: str | int | Decimal) -> Decimal:
    """Parse a major-unit amount exactly. Floats/bools are rejected; underscores are allowed."""
    _reject_float(value)
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        d = Decimal(value)
    elif isinstance(value, str):
        try:
            d = Decimal(value.replace("_", "").strip())
        except InvalidOperation:
            raise MoneyError(f"not a decimal amount: {value!r}") from None
    else:
        raise FloatRejectedError(f"unsupported money input type {type(value).__name__}")
    if not d.is_finite():
        raise MoneyError(f"amount must be finite: {value!r}")
    return d


class Money(BaseModel):
    """An exact amount of one asset, stored as an integer number of minor units."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    minor: StrictInt
    asset: Asset

    # --- construction -------------------------------------------------------------------------
    @classmethod
    def of(cls, major: str | int | Decimal, code: str | Asset) -> Money:
        """Build from a major-unit amount, e.g. ``Money.of("1_000_000.50", "NGN")``. Must be exact."""
        a = asset(code) if isinstance(code, str) else code
        f = Fraction(to_decimal_exact(major)) * a.scale  # exact; Decimal ops would round at 28 digits
        if f.denominator != 1:
            raise InexactAmountError(f"{major!r} has more than {a.decimals} decimals for {a.code}")
        return cls(minor=f.numerator, asset=a)

    @classmethod
    def from_minor(cls, minor: int, code: str | Asset) -> Money:
        _reject_float(minor)
        a = asset(code) if isinstance(code, str) else code
        return cls(minor=minor, asset=a)

    @classmethod
    def zero(cls, code: str | Asset) -> Money:
        return cls.from_minor(0, code)

    # --- views --------------------------------------------------------------------------------
    def to_decimal(self) -> Decimal:
        """Exact Decimal (built from digits, never via context arithmetic, which rounds)."""
        sign = 1 if self.minor < 0 else 0
        digits = tuple(int(c) for c in str(abs(self.minor)))
        return Decimal((sign, digits, -self.asset.decimals))

    def to_fraction(self) -> Fraction:
        return Fraction(self.minor, self.asset.scale)

    def __str__(self) -> str:
        dec = self.asset.decimals
        s = str(abs(self.minor)).rjust(dec + 1, "0")
        body = f"{s[:-dec]}.{s[-dec:]}" if dec else s
        return f"{'-' if self.minor < 0 else ''}{body} {self.asset.code}"

    # --- arithmetic ---------------------------------------------------------------------------
    def _same(self, other: object) -> Money:
        if not isinstance(other, Money):
            _reject_float(other)
            raise TypeError(f"cannot combine Money with {type(other).__name__}")
        if other.asset != self.asset:
            raise CurrencyMismatchError(f"{self.asset.code} vs {other.asset.code}: convert() explicitly first")
        return other

    def __add__(self, other: object) -> Money:
        o = self._same(other)
        return Money(minor=self.minor + o.minor, asset=self.asset)

    def __sub__(self, other: object) -> Money:
        o = self._same(other)
        return Money(minor=self.minor - o.minor, asset=self.asset)

    def __neg__(self) -> Money:
        return Money(minor=-self.minor, asset=self.asset)

    def __abs__(self) -> Money:
        return Money(minor=abs(self.minor), asset=self.asset)

    def __mul__(self, k: object) -> Money:
        _reject_float(k)
        if not isinstance(k, int):
            raise TypeError("Money can only be multiplied by an int")
        return Money(minor=self.minor * k, asset=self.asset)

    __rmul__ = __mul__

    # --- comparison (raises across assets; never silently False) -------------------------------
    def __lt__(self, other: object) -> bool:
        return self.minor < self._same(other).minor

    def __le__(self, other: object) -> bool:
        return self.minor <= self._same(other).minor

    def __gt__(self, other: object) -> bool:
        return self.minor > self._same(other).minor

    def __ge__(self, other: object) -> bool:
        return self.minor >= self._same(other).minor

    def __hash__(self) -> int:
        return hash((self.minor, self.asset.code, self.asset.decimals))


def _parse_rate_value(v: Any) -> Fraction:
    _reject_float(v)
    if isinstance(v, Fraction):
        f = v
    elif isinstance(v, int | Decimal):
        f = Fraction(v)
    elif isinstance(v, str):
        s = v.replace("_", "").strip()
        f = Fraction(s) if "/" in s else Fraction(to_decimal_exact(s))
    else:
        raise FloatRejectedError(f"unsupported rate type {type(v).__name__}")
    if f <= 0:
        raise MoneyError("rate must be positive")
    return f


class Rate(BaseModel):
    """An exact rational exchange rate: ``1 base = value quote`` (in major units)."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    base: Asset
    quote: Asset
    value: Fraction
    as_of: datetime
    max_age: timedelta

    @field_validator("value", mode="before")
    @classmethod
    def _value(cls, v: Any) -> Fraction:
        return _parse_rate_value(v)

    @field_validator("as_of")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("rate timestamps must be timezone-aware")
        return v

    @field_validator("max_age")
    @classmethod
    def _positive_age(cls, v: timedelta) -> timedelta:
        if v <= timedelta(0):
            raise ValueError("max_age must be positive")
        return v

    @field_serializer("value")
    def _ser_value(self, v: Fraction) -> str:
        return f"{v.numerator}/{v.denominator}"

    def check_fresh(self, now: datetime) -> None:
        if now.tzinfo is None:
            raise ValueError("decision time must be timezone-aware")
        age = now - self.as_of
        if age < timedelta(0):
            raise StaleRateError(f"rate {self.base}->{self.quote} is dated in the future")
        if age > self.max_age:
            raise StaleRateError(f"rate {self.base}->{self.quote} is {age} old (max {self.max_age})")


def ceil_away_from_zero(x: Fraction) -> int:
    """``sign(x) * ceil(|x|)``: the integer of equal or larger magnitude nearest to x.

    ANY non-zero remainder moves away from zero (-15.3217 -> -15.33, -15.325 -> -15.33, 15.3201 -> 15.33).
    This is NOT half-away-from-zero (round-to-nearest), and NOT ``ceil(x)`` (which is toward +inf for negatives).
    The Z3 analyser (M4) must encode exactly this function. See docs/SPEC_AMENDMENTS.md A-001.
    """
    q, r = divmod(x.numerator, x.denominator)  # floor division
    if r == 0:
        return q
    return q + 1 if x > 0 else q


def convert_minor_units(minor: int, from_decimals: int, to_decimals: int, rate: Fraction) -> int:
    """THE conversion semantics shared by runtime and analyser.

    exact = minor / 10^from * rate * 10^to, then rounded away from zero to an integer minor unit.
    """
    _reject_float(minor)
    exact = Fraction(minor * 10**to_decimals) * rate / (10**from_decimals)
    return ceil_away_from_zero(exact)


class ConversionRecord(BaseModel):
    """A conversion as the audit log stores it (D-021).

    ``amount`` (rounded) is the canonical value used by every rule and aggregate. ``exact`` is the unrounded
    rational, kept only as a debug field so a later dispute can see the rounding, never as a second amount.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    source: Money
    amount: Money
    exact: Fraction
    rate: Rate
    decided_at: datetime

    @field_serializer("exact")
    def _ser_exact(self, v: Fraction) -> str:
        return f"{v.numerator}/{v.denominator}"


def convert_with_record(m: Money, rate: Rate, now: datetime) -> ConversionRecord:
    """Convert and return the audit record. Stale or mismatched rates raise."""
    if m.asset != rate.base:
        raise RateMismatchError(f"rate base {rate.base} does not match amount asset {m.asset}")
    rate.check_fresh(now)
    exact = Fraction(m.minor * rate.quote.scale) * rate.value / m.asset.scale
    minor = convert_minor_units(m.minor, m.asset.decimals, rate.quote.decimals, rate.value)
    return ConversionRecord(
        source=m, amount=Money(minor=minor, asset=rate.quote), exact=exact, rate=rate, decided_at=now
    )


def convert(m: Money, rate: Rate, now: datetime) -> Money:
    """Convert ``m`` using ``rate`` at decision time ``now``. Stale or mismatched rates raise.

    Chained conversions (e.g. USD -> NGN -> USDC) round at every step; the accumulated magnitude inflation is
    intentional and fail-closed (D-020).
    """
    return convert_with_record(m, rate, now).amount
