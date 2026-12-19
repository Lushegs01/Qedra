"""LLM policy drafting from SOPs (spec 5.5 job 2, milestone M11).

The model proposes; the solver decides. A draft is only a hypothesis:

1. the strong model writes PLX from the SOP and the tool schema;
2. the draft is parsed and type-checked against the binding the schema imports; on failure, one repair round on the
   cheap model, then one on the strong model (rule 13), each given the exact error;
3. a draft that still fails is ``invalid`` and can never be approved;
4. a valid draft is analysed (spec 5.3: contradictions, dead rules, coverage, loopholes against its goals);
5. nothing here activates anything: activation goes through ``DraftStore`` and needs a human approval.

Prose goals (no ``ensure``) cannot be checked, and a goal written by the same model that wrote the rules can share its
mistake; the report lists each goal so the approver reads them against the SOP (see ``DraftResult.notes``).
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from qedra.core.analysis.encode import AnalysisFacts
from qedra.core.drafting.model import Attempt, DraftResult, DraftStatus
from qedra.core.llm.client import REPAIR_LADDER, LLMClient, LLMError, Tier
from qedra.core.plx.binding import Binding, FieldKind
from qedra.core.plx.parser import PlxSyntaxError
from qedra.core.plx.types import PlxTypeError
from qedra.report.policy import BindingNotFoundError, analyse, checked_policy

MAX_SOP_CHARS = 60_000
_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*\n(?P<body>.*?)\n\s*```\s*$", re.DOTALL)


class DraftOutput(BaseModel):
    """What the model returns (strict JSON schema)."""

    model_config = ConfigDict(extra="forbid")

    policy: str = Field(description="The complete PLX policy text, nothing else.")
    ambiguities: list[str] = Field(description="SOP sentences open to more than one reading, and how each was read.")
    uncovered: list[str] = Field(description="SOP requirements PLX cannot express.")


def describe_binding(b: Binding) -> str:
    lines = [f'tool "{b.target}"']
    for name, spec in sorted(b.fields.items()):
        kind = spec.kind.value
        extra: list[str] = []
        if spec.kind is FieldKind.MONEY:
            extra.append(f"money in {sorted(spec.assets)}")
        if not spec.required:
            extra.append("optional")
        if spec.pii:
            extra.append("personal data")
        lines.append(f"- call.{name}: {kind}" + (f" ({', '.join(extra)})" if extra else ""))
    return "\n".join(lines)


def _strip_fence(text: str) -> str:
    m = _FENCE.match(text)
    return layout((m.group("body") if m else text).strip()) + "\n"


_ITEM_START = re.compile(r"\s+(?=(?:goal|deny|require_approval|allow|allow_self_approval)\b|\}|ensure\b)")


def layout(text: str) -> str:
    """One policy item per line (``ensure`` indented under its goal), outside string literals and comments.

    Models sometimes return a policy on one line; line numbers in findings and the review's fix check need items
    on their own lines. Text that is already laid out is returned unchanged."""
    out: list[str] = []
    for line in text.splitlines():
        code, _, comment = line.partition("//")
        parts = re.split(r'("(?:[^"\\]|\\.)*")', code)  # odd indices are string literals
        pieces: list[str] = [""]
        for i, part in enumerate(parts):
            if i % 2:
                pieces[-1] += part
                continue
            chunks = _ITEM_START.split(part)
            pieces[-1] += chunks[0]
            pieces.extend(chunks[1:])
        if len(pieces) == 1:
            out.append(line)
            continue
        if comment:
            pieces[-1] += "//" + comment
        for j, piece in enumerate(pieces):
            p = piece.strip()
            if not p:
                continue
            indent = "" if j == 0 or p.startswith("}") else ("    " if p.startswith("ensure") else "  ")
            out.append((line[: len(line) - len(line.lstrip())] if j == 0 else indent) + p)
    return "\n".join(out)


def _binding_for(tool: str, tools: Any, overlay: Any) -> Binding:
    probe = f'policy probe for tool "{tool}" {{\n  allow when false\n}}\n'
    return checked_policy(probe, tools=tools, overlay=overlay).binding


def draft_policy(
    sop: str,
    *,
    tool: str,
    tools: Any,
    overlay: Any = None,
    client: LLMClient,
    facts: AnalysisFacts | None = None,
    n_max: int = 8,
    controls: str | None = None,
) -> DraftResult:
    """Draft, check and analyse a PLX policy for ``tool``. Never activates anything."""
    if len(sop) > MAX_SOP_CHARS:
        raise ValueError(f"SOP is {len(sop)} characters; the limit is {MAX_SOP_CHARS}")
    binding = _binding_for(tool, tools, overlay)  # raises BindingNotFoundError before any model call
    schema = describe_binding(binding)
    spent_before = client.ledger.cost_usd
    attempts: list[Attempt] = []

    def done(res: DraftResult) -> DraftResult:
        res.cost_usd = client.ledger.cost_usd - spent_before
        return res

    first = "draft_policy" if controls is None else "draft_review"  # review: rules = today's controls, goals = SOP
    first_values = {"schema": schema, "sop": sop, "tool": tool}
    if controls is not None:
        if len(controls) > MAX_SOP_CHARS:
            raise ValueError(f"controls are {len(controls)} characters; the limit is {MAX_SOP_CHARS}")
        first_values["controls"] = controls
        sop = f"{sop}\n\nControls the payout system enforces today (rules describe only these):\n{controls}"
    try:
        out = client.call(first, first_values, DraftOutput, "strong")
    except LLMError as e:
        attempts.append(Attempt(first, "strong", f"{e.kind}: {e}"))
        return done(DraftResult(DraftStatus.FAILED, tool, None, None, None, attempts, error=e.kind))

    text = _strip_fence(out.policy)
    ambiguities, uncovered = list(out.ambiguities), list(out.uncovered)
    ladder: list[Tier] = list(REPAIR_LADDER)
    prompt: str = first
    tier: Tier = "strong"
    while True:
        try:
            cp = checked_policy(text, tools=tools, overlay=overlay)
            if cp.binding.target != tool:
                raise BindingNotFoundError(f"draft targets {cp.binding.target!r}, not {tool!r}")
        except (PlxSyntaxError, PlxTypeError, BindingNotFoundError) as e:
            attempts.append(Attempt(prompt, tier, f"{type(e).__name__}: {e}"))
            if not ladder:
                return done(DraftResult(DraftStatus.INVALID, tool, text, None, None, attempts, ambiguities, uncovered,
                                        error=str(e)))  # fmt: skip
            tier = ladder.pop(0)
            prompt = "repair_policy" if controls is None else "repair_review"
            values = {"schema": schema, "sop": sop, "tool": tool, "draft": text, "error": f"{type(e).__name__}: {e}"}
            try:
                fixed = client.call(prompt, values, DraftOutput, tier)
            except LLMError as le:
                attempts.append(Attempt(prompt, tier, f"{le.kind}: {le}"))
                return done(DraftResult(DraftStatus.INVALID, tool, text, None, None, attempts, ambiguities, uncovered,
                                        error=le.kind))  # fmt: skip
            text = _strip_fence(fixed.policy)
            continue
        attempts.append(Attempt(prompt, tier, None))
        break

    report = analyse(cp, f"draft:{tool}", facts or AnalysisFacts(), n_max=n_max)
    return done(DraftResult(DraftStatus.VALID, tool, text, cp, report, attempts, ambiguities, uncovered))
