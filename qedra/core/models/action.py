"""The normalised Action: anything that might move money (Section 5.1)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from qedra.core.models.money import FloatRejectedError, Money

# JSON values with exact numbers only: int, Decimal (parsed with parse_float=Decimal) — never float.
type JsonScalar = str | int | Decimal | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]


def parse_json_exact(raw: str | bytes) -> JsonValue:
    """Parse JSON keeping every non-integer number as an exact ``Decimal``."""

    def _no_const(c: str) -> object:
        raise ValueError(f"non-finite JSON number {c} rejected")

    value: JsonValue = json.loads(raw, parse_float=Decimal, parse_constant=_no_const)
    return value


def _check_no_float(v: object, path: str = "$") -> None:
    if isinstance(v, float):
        raise FloatRejectedError(f"float at {path}; parse tool arguments with parse_json_exact()")
    if isinstance(v, dict):
        for k, x in v.items():
            _check_no_float(x, f"{path}.{k}")
    elif isinstance(v, list | tuple):
        for i, x in enumerate(v):
            _check_no_float(x, f"{path}[{i}]")


def exact_decimal_str(d: Decimal) -> str:
    """Exact canonical text for a finite Decimal: no exponent, no trailing fractional zeros.

    Uses integer arithmetic only. ``Decimal.normalize()`` would round to the context precision (28 digits),
    which would make two different large amounts canonicalise identically.
    """
    if not d.is_finite():
        raise ValueError("non-finite decimal")
    sign, digits, exp = d.as_tuple()
    if not isinstance(exp, int):  # pragma: no cover - excluded by is_finite above
        raise ValueError("non-finite decimal")
    n = int("".join(map(str, digits)) or "0")
    while exp < 0 and n % 10 == 0 and n != 0:
        n //= 10
        exp += 1
    if n == 0:
        return "0"
    if exp >= 0:
        body = str(n * 10**exp)
    else:
        s = str(n).rjust(-exp + 1, "0")
        body = f"{s[:exp]}.{s[exp:]}"
    return f"-{body}" if sign else body


def _canon(v: object) -> object:
    if isinstance(v, Decimal):
        # 1.50 and 1.5 canonicalise identically; tagged so a number never collides with a string.
        return {"$dec": exact_decimal_str(v)}
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_canon(x) for x in v]
    return v


def canonical_json(v: object) -> str:
    """Deterministic JSON encoding used for hashing arguments and audit records."""
    _check_no_float(v)
    return json.dumps(_canon(v), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class ActionKind(StrEnum):
    CONTRACT_FUNCTION = "contract_function"
    CHAIN_TX = "chain_tx"
    TOOL_CALL = "tool_call"


class ActorKind(StrEnum):
    AGENT = "agent"
    USER = "user"
    SERVICE = "service"


class Actor(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    kind: ActorKind
    roles: frozenset[str] = frozenset()
    on_behalf_of: str | None = None  # the human user an agent acts for, if any


class ContractFunctionTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["contract_function"] = "contract_function"
    contract: str = Field(min_length=1)
    function_signature: str = Field(min_length=1)  # e.g. "deposit(uint256,address)"
    address: str | None = None


class ChainTxTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["chain_tx"] = "chain_tx"
    chain_id: StrictInt = Field(ge=1)
    to: str | None  # None = contract creation
    from_: str = Field(alias="from")
    nonce: StrictInt = Field(ge=0)
    value_wei: StrictInt = Field(ge=0)
    data: str = "0x"
    tx_hash: str | None = None


class ToolTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["tool_call"] = "tool_call"
    tool: str = Field(min_length=1)
    server: str | None = None  # MCP server / API host


Target = Annotated[ContractFunctionTarget | ChainTxTarget | ToolTarget, Field(discriminator="kind")]


class Provenance(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str | None = None
    prompt_id: str | None = None
    framework: str | None = None
    parent_action_id: str | None = None


class Action(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    kind: ActionKind
    tenant: str = Field(min_length=1)
    actor: Actor
    target: Target
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    money: dict[str, Money] = Field(default_factory=dict)  # typed amounts extracted from arguments
    timestamp: datetime
    idempotency_key: str | None = None
    provenance: Provenance = Field(default_factory=Provenance)

    @field_validator("arguments", mode="before")
    @classmethod
    def _no_floats(cls, v: object) -> object:
        # Must run on raw input: in lax mode pydantic would coerce a float into a (lossy) Decimal.
        _check_no_float(v)
        return v

    @field_validator("timestamp")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("action timestamps must be timezone-aware")
        return v

    @model_validator(mode="after")
    def _kind_matches_target(self) -> Self:
        if self.target.kind != self.kind.value:
            raise ValueError(f"action kind {self.kind} does not match target kind {self.target.kind}")
        return self

    def canonical_arguments_hash(self) -> str:
        """SHA-256 of the canonical arguments; identical retries hash identically (Section 5.4)."""
        return hashlib.sha256(canonical_json(self.arguments).encode()).hexdigest()

    def dedup_key(self) -> tuple[str, ...] | None:
        """Idempotency key per Section 5.4, or None if the call carries no key."""
        t = self.target
        if isinstance(t, ChainTxTarget):
            return ("chain", str(t.chain_id), t.from_.lower(), str(t.nonce))
        if self.idempotency_key is None:
            return None
        name = t.tool if isinstance(t, ToolTarget) else t.function_signature
        return (self.tenant, self.actor.id, name, self.idempotency_key)
