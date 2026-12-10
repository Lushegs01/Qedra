"""Facts the rules may use (Section 5.1). Chain state is added in M8."""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from qedra.core.models.money import Asset, Money, Rate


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
    """The principal an action is made for (or an approver).

    ``roles`` are every role the person holds (used for approvals); ``role`` is the one role the current session acts
    in, which is what PLX ``user.role`` reads (D-059). An action whose session has no active role cannot match a
    ``user.role`` rule: the fact is missing and the action is held.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    roles: frozenset[str] = frozenset()
    role: str | None = None
    kyc_tier: StrictInt = Field(ge=0, default=0)


class ChainFacts(BaseModel):
    """Post-state facts from simulating a transaction on a fork (filled by the M8 simulator)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    invariants: dict[str, bool] = Field(default_factory=dict)
    balance_changes: dict[str, Money] = Field(default_factory=dict)
    block: StrictInt | None = None

    def invariant(self, name: str) -> bool:
        try:
            return self.invariants[name]
        except KeyError:
            raise MissingFactError(f"invariant {name!r} was not evaluated on the post-state") from None

    def balance_change(self, account: str) -> Money:
        try:
            return self.balance_changes[account]
        except KeyError:
            raise MissingFactError(f"no simulated balance change for {account!r}") from None


class Context(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    now: datetime
    beneficiaries: dict[str, BeneficiaryRecord] = Field(default_factory=dict)
    user: UserFacts | None = None
    rates: tuple[Rate, ...] = ()
    allowlists: dict[str, frozenset[str]] = Field(default_factory=dict)
    chain: ChainFacts | None = None

    _v = field_validator("now")(_aware)

    def require_user(self) -> UserFacts:
        if self.user is None:
            raise MissingFactError("no user facts in the context")
        return self.user

    def require_chain(self) -> ChainFacts:
        if self.chain is None:
            raise MissingFactError("no simulated post-state in the context")
        return self.chain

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
