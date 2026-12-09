"""References to PLX rules and contract invariants. The PLX AST itself lives in ``qedra.core.plx`` (M3)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class SourceSpan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    file: str | None = None
    line: StrictInt = Field(ge=1)
    column: StrictInt = Field(ge=1)


class RuleRef(BaseModel):
    """Identifies the exact rule (in the exact policy version) that produced a decision."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    policy: str = Field(min_length=1)
    policy_version: str = Field(min_length=1)  # content hash of the policy source
    rule_index: StrictInt = Field(ge=0)
    text: str
    span: SourceSpan | None = None


class InvariantOrigin(StrEnum):
    TEMPLATE = "template"
    LLM = "llm"  # always a hypothesis until a checker confirms it
    USER = "user"


class InvariantStatus(StrEnum):
    PROPOSED = "proposed"
    VALIDATED = "validated"  # compiles and holds at deployment
    DISCARDED = "discarded"


class Invariant(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    name: str
    description: str
    origin: InvariantOrigin
    status: InvariantStatus = InvariantStatus.PROPOSED
    economic: bool = False
    harness_path: str | None = None
    discard_reason: str | None = None
