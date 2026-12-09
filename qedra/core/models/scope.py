"""Machine-readable scope of a PROVEN result (Section 5.1).

A PROVEN without a :class:`Scope` cannot be constructed (see ``verdict.py``). The benchmark harness decides whether
a known bug lies inside or outside a PROVEN's scope using :meth:`Scope.covers` alone, with no human input.

Each bound is an ``int`` (bounded), ``"unbounded"`` (the checker covered every value, e.g. a Z3 proof over all
inputs) or ``"not_applicable"`` (the dimension does not exist for this checker). When a known bug *needs* a
dimension that a scope marks ``"not_applicable"``, :meth:`Scope.covers` answers ``True`` (treat as inside scope):
that is the conservative reading, because it counts the case as a potential false PROVEN against us rather than
excusing it as a scope gap.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

Bound = Literal["unbounded", "not_applicable"] | StrictInt
_SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")


class Assumption(BaseModel):
    """A structured predicate the result depends on, e.g. ``oracle_price_in_range(lo=.., hi=..)``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    params: dict[str, str | StrictInt] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _snake(cls, v: str) -> str:
        if not _SNAKE.match(v):
            raise ValueError(f"assumption names are snake_case predicates: {v!r}")
        return v


class ForkBlockRange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    chain_id: StrictInt
    start: StrictInt = Field(ge=0)
    end: StrictInt = Field(ge=0)

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.end < self.start:
            raise ValueError("fork block range end < start")
        return self


class TimeWindow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    start: datetime
    end: datetime

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("time window bounds must be timezone-aware")
        if self.end < self.start:
            raise ValueError("time window end < start")
        return self


class BugRequirement(BaseModel):
    """What a known bug needs in order to be reachable. Written in ``bench/`` ground truth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    call_depth: StrictInt | None = None
    loop_iterations: StrictInt | None = None
    sequence_length: StrictInt | None = None
    fork_block: tuple[StrictInt, StrictInt] | None = None  # (chain_id, block)
    at_time: datetime | None = None
    currencies: frozenset[str] = frozenset()
    # Assumptions the exploit must break (e.g. "oracle_price_in_range"). If the PROVEN assumed any of these,
    # the bug is outside that PROVEN's scope.
    breaks_assumptions: frozenset[str] = frozenset()


def _within(bound: Bound, need: int | None) -> bool:
    if need is None:
        return True
    if isinstance(bound, str):  # "unbounded" | "not_applicable" (see module docstring)
        return True
    return need <= bound


class Scope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    max_call_depth: Bound
    max_loop_iterations: Bound
    max_sequence_length: Bound
    fork_block_range: ForkBlockRange | None
    time_window: TimeWindow | None
    currency_set: frozenset[str]
    solver: str = Field(min_length=1)
    solver_version: str = Field(min_length=1)
    assumptions: tuple[Assumption, ...] = ()
    notes: str | None = None

    @field_validator("max_call_depth", "max_loop_iterations", "max_sequence_length")
    @classmethod
    def _non_negative(cls, v: Bound) -> Bound:
        if isinstance(v, int) and v < 0:
            raise ValueError("bounds must be >= 0")
        return v

    def covers(self, req: BugRequirement) -> bool:
        """True iff a bug with requirement ``req`` lies inside this scope."""
        if not (
            _within(self.max_call_depth, req.call_depth)
            and _within(self.max_loop_iterations, req.loop_iterations)
            and _within(self.max_sequence_length, req.sequence_length)
        ):
            return False
        if req.fork_block is not None and self.fork_block_range is not None:
            chain, block = req.fork_block
            fr = self.fork_block_range
            if chain != fr.chain_id or not (fr.start <= block <= fr.end):
                return False
        if (
            req.at_time is not None
            and self.time_window is not None
            and not (self.time_window.start <= req.at_time <= self.time_window.end)
        ):
            return False
        if req.currencies and self.currency_set and not req.currencies <= self.currency_set:
            return False
        assumed = {a.name for a in self.assumptions}
        return not (req.breaks_assumptions & assumed)
