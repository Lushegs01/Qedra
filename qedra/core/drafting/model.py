"""Draft data types (M11). No LLM imports here: the Guard gateway reads drafts through ``store``."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from qedra.core.plx.types import CheckedPolicy
from qedra.report.policy import PolicyReport

Tier = Literal["cheap", "strong"]


class DraftStatus(StrEnum):
    VALID = "valid"  # parses and type-checks; analysed
    INVALID = "invalid"  # still rejected by the parser or type checker after the repair rounds
    FAILED = "failed"  # no usable model output (budget, refusal, provider error)


@dataclass(frozen=True)
class Attempt:
    prompt: str
    tier: Tier
    error: str | None  # the parser / type-checker / model error this attempt ended with, or None if it was accepted


@dataclass
class DraftResult:
    status: DraftStatus
    tool: str
    text: str | None
    checked: CheckedPolicy | None
    report: PolicyReport | None
    attempts: list[Attempt]
    ambiguities: list[str] = field(default_factory=list)
    uncovered: list[str] = field(default_factory=list)
    cost_usd: Decimal = Decimal(0)
    error: str | None = None

    @property
    def notes(self) -> list[str]:
        """What the approver must check by hand: the analysis can only test the rules against the goals as written."""
        out = ["Machine-drafted (LLM). Read every goal against the SOP: a goal that misstates the SOP hides loopholes."]
        if self.checked is not None:
            prose = [g.text for g in self.checked.policy.goals if g.ensure is None]
            if prose:
                out.append(f"Goals without an `ensure` clause cannot be checked: {prose}")
            if not self.checked.policy.goals:
                out.append("The draft states no goals, so no loophole search ran.")
        out += [f"Ambiguous SOP text: {a}" for a in self.ambiguities]
        out += [f"Not expressible in PLX (enforce elsewhere): {u}" for u in self.uncovered]
        return out
