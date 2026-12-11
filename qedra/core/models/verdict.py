"""Static verdicts (Verify, policy analysis) and runtime decisions (Guard).

The honesty rules are enforced by construction:

* PROVEN requires a complete :class:`Scope` and a :class:`ProofCertificate`.
* VIOLATED requires a counterexample whose ``reproduced`` flag is True (rule 3).
* UNKNOWN requires a typed reason and may carry neither a scope nor a counterexample.
* ALLOW requires the allow rule that fired; DENY requires a reason; HOLD requires roles or an unknown reason.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from qedra.core.models.evidence import (
    COUNTEREXAMPLE_TYPES,
    Evidence,
    ProofCertificate,
    RuleBlockEvidence,
)
from qedra.core.models.rule import RuleRef
from qedra.core.models.scope import Scope


class Outcome(StrEnum):
    PROVEN = "PROVEN"
    VIOLATED = "VIOLATED"
    UNKNOWN = "UNKNOWN"


class UnknownReason(StrEnum):
    TIMEOUT = "timeout"
    UNSUPPORTED_FEATURE = "unsupported_feature"
    BUDGET_EXHAUSTED = "budget_exhausted"
    SEQUENCE_BOUND = "sequence_bound"
    OUT_OF_SCOPE = "out_of_scope"
    TOOL_ERROR = "tool_error"
    NOT_REPRODUCED = "not_reproduced"  # a candidate counterexample that did not replay
    MISSING_FACT = "missing_fact"
    STALE_RATE = "stale_rate"
    INTERNAL_ERROR = "internal_error"


class Verdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    subject: str = Field(min_length=1)  # property / goal / rule-set id
    outcome: Outcome
    scope: Scope | None = None
    evidence: Evidence | None = None
    unknown_reason: UnknownReason | None = None
    detail: str = ""
    cost_usd: Decimal = Decimal(0)
    seconds: Decimal = Decimal(0)

    @model_validator(mode="after")
    def _honest(self) -> Self:
        if self.outcome is Outcome.PROVEN:
            if self.scope is None:
                raise ValueError("PROVEN requires a machine-readable Scope")
            if not isinstance(self.evidence, ProofCertificate):
                raise ValueError("PROVEN requires a ProofCertificate")
            if self.unknown_reason is not None:
                raise ValueError("PROVEN cannot carry an unknown_reason")
        elif self.outcome is Outcome.VIOLATED:
            if not isinstance(self.evidence, COUNTEREXAMPLE_TYPES):
                raise ValueError("VIOLATED requires a counterexample")
            if not self.evidence.reproduced:
                raise ValueError("VIOLATED requires a counterexample that reproduced")
            if self.unknown_reason is not None:
                raise ValueError("VIOLATED cannot carry an unknown_reason")
        else:
            if self.unknown_reason is None:
                raise ValueError("UNKNOWN requires a reason")
            if self.scope is not None or isinstance(self.evidence, ProofCertificate):
                raise ValueError("UNKNOWN must not carry proof material")
            if isinstance(self.evidence, COUNTEREXAMPLE_TYPES) and self.evidence.reproduced:
                raise ValueError("a reproduced counterexample is VIOLATED, not UNKNOWN")
        return self


class DecisionOutcome(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    HOLD = "HOLD"


class SystemReason(StrEnum):
    """Deny/hold reasons that do not come from a policy rule."""

    DEFAULT_DENY = "default_deny"
    IDEMPOTENCY_COLLISION = "idempotency_collision"
    ENGINE_ERROR = "engine_error"
    UNKNOWN_FACT = "unknown_fact"
    APPROVAL_EXPIRED = "approval_expired"
    APPROVAL_REJECTED = "approval_rejected"
    SCHEMA_VIOLATION = "schema_violation"
    NO_POLICY = "no_policy"
    CONTEXT_UNAVAILABLE = "context_unavailable"  # the caller's facts (user, beneficiaries, rates) could not be loaded
    INVALID_CALL = "invalid_call"  # the call could not even be represented as an Action (e.g. a float argument)
    SIMULATION_FAILED = "simulation_failed"  # on-chain: the transaction could not be simulated faithfully (spec 7.2)
    SIMULATION_REVERTED = "simulation_reverted"  # on-chain: the transaction reverts in simulation; never signed


class Decision(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    action_id: str
    outcome: DecisionOutcome
    policy_version: str
    decided_at: datetime
    fired: tuple[RuleRef, ...] = ()
    reason: str | None = None
    system_reason: SystemReason | None = None
    required_roles: frozenset[str] = frozenset()
    unknown_reason: UnknownReason | None = None
    evidence: tuple[RuleBlockEvidence, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.outcome is DecisionOutcome.ALLOW:
            if not self.fired:
                raise ValueError("ALLOW requires the allow rule that fired")
            if self.system_reason or self.unknown_reason or self.required_roles:
                raise ValueError("ALLOW cannot carry deny/hold reasons")
        elif self.outcome is DecisionOutcome.DENY:
            if self.reason is None and self.system_reason is None:
                raise ValueError("DENY requires a rule reason or a system reason")
        elif not self.required_roles and self.unknown_reason is None:
            raise ValueError("HOLD requires required roles or an unknown reason")
        return self
