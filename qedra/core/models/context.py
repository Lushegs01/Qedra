"""Facts the rules may use (Section 5.1). Chain state is added in M8."""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from qedra.core.models.money import Asset, Rate


class MissingFactError(LookupError):
    """A rule needed a fact the context does not hold. Guard maps this to UNKNOWN / HOLD."""


def _aware(v: datetime) -> datetime:
    if v.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return v


class BeneficiaryRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    first_seen: datetime  # first registered with, or seen by, QEDRA
    verification_tier: StrictInt = Field(ge=0)
    country: str = Field(pattern=r"^[A-Z]{2}$")

    _v = field_validator("first_seen")(_aware)

    def age(self, now: datetime) -> timedelta:
        return now - self.first_seen


class UserFacts(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    roles: frozenset[str] = frozenset()
    kyc_tier: StrictInt = Field(ge=0, default=0)


class Context(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    now: datetime
    beneficiaries: dict[str, BeneficiaryRecord] = Field(default_factory=dict)
    user: UserFacts | None = None
    rates: tuple[Rate, ...] = ()
    allowlists: dict[str, frozenset[str]] = Field(default_factory=dict)

    _v = field_validator("now")(_aware)

    def beneficiary(self, bid: str) -> BeneficiaryRecord:
        try:
            return self.beneficiaries[bid]
        except KeyError:
            raise MissingFactError(f"no beneficiary record for {bid!r}") from None

    def rate(self, base: Asset, quote: Asset) -> Rate:
        """Return the fresh rate base->quote, or raise (missing → MissingFactError, stale → StaleRateError)."""
        for r in self.rates:
            if r.base == base and r.quote == quote:
                r.check_fresh(self.now)
                return r
        raise MissingFactError(f"no rate {base.code}->{quote.code}")

    def allowlist(self, name: str) -> frozenset[str]:
        try:
            return self.allowlists[name]
        except KeyError:
            raise MissingFactError(f"no allowlist {name!r}") from None
