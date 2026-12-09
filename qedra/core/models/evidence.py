"""Evidence objects: proofs and counterexamples (Section 1, rules 2-3)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from qedra.core.models.action import Action, JsonValue
from qedra.core.models.rule import RuleRef


class ProofCertificate(BaseModel):
    """What a checker ran to establish a PROVEN: enough to re-run it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["proof"] = "proof"
    tool: str
    tool_version: str
    command: tuple[str, ...]
    log_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    artifact_path: str | None = None


class FoundryTestCounterexample(BaseModel):
    """A runnable exploit test. Counts only once it has been executed and demonstrated the bug."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["foundry_test"] = "foundry_test"
    test_file: str
    test_name: str = Field(pattern=r"^test_QEDRA_\w+$")
    replay_command: tuple[str, ...]
    reproduced: bool
    attacker_profit: str | None = None  # human-readable, for economic exploits


class TxTraceCounterexample(BaseModel):
    """A simulated transaction whose post-state breaks a rule or invariant."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["tx_trace"] = "tx_trace"
    chain_id: StrictInt
    fork_block: StrictInt
    trace_ref: str
    reproduced: bool


class ActionSequenceCounterexample(BaseModel):
    """A loophole: a sequence every rule allows that breaks a stated goal."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["action_sequence"] = "action_sequence"
    goal: str
    actions: tuple[Action, ...] = Field(min_length=1)
    reproduced: bool  # True only after replay through the runtime engine allowed every action


class RuleBlockEvidence(BaseModel):
    """Runtime: the exact rule and (masked) inputs that blocked or held an action."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["rule_block"] = "rule_block"
    rule: RuleRef
    inputs: dict[str, JsonValue]


Counterexample = Annotated[
    FoundryTestCounterexample | TxTraceCounterexample | ActionSequenceCounterexample,
    Field(discriminator="kind"),
]

Evidence = Annotated[
    ProofCertificate
    | FoundryTestCounterexample
    | TxTraceCounterexample
    | ActionSequenceCounterexample
    | RuleBlockEvidence,
    Field(discriminator="kind"),
]

COUNTEREXAMPLE_TYPES = (
    FoundryTestCounterexample,
    TxTraceCounterexample,
    ActionSequenceCounterexample,
)
