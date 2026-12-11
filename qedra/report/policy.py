"""Policy analysis reports (spec 5.3): consistency, loopholes against stated goals, coverage gaps.

Like the Verify report, the JSON is the source of truth and the other formats are views. Every loophole listed was
replayed through the runtime engine (``replay.ok``); one that did not replay is reported as UNKNOWN, never as a
loophole. "No loophole" is always "no loophole within k actions", never "safe". Witness values are synthetic
(produced by the solver), not customer data.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from qedra import __version__
from qedra.core.analysis.encode import AnalysisFacts, RateSpec
from qedra.core.analysis.policy import (
    Budget,
    LoopholeStatus,
    RuleStatus,
    Witness,
    check_consistency,
    coverage,
    find_loophole,
)
from qedra.core.plx.binding import Binding
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import CheckedPolicy, check

SCHEMA = "qedra.policy-report/1"


class FactsFile(BaseModel):
    """Optional facts for analysis: rates (exact decimal strings, with optional bounds) and allowlists."""

    model_config = ConfigDict(extra="forbid")
    rates: dict[str, dict[str, str]] = {}  # "USD/NGN": {"current": "1520.5", "min": "1400", "max": "1700"}
    allowlists: dict[str, list[str]] = {}

    def facts(self) -> AnalysisFacts:
        rates = {}
        for pair, r in self.rates.items():
            base, quote = pair.split("/")
            lo, hi = r.get("min"), r.get("max")
            rates[(base, quote)] = RateSpec(
                Fraction(r["current"]), Fraction(lo) if lo else None, Fraction(hi) if hi else None
            )
        return AnalysisFacts(rates=rates, allowlists={k: frozenset(v) for k, v in self.allowlists.items()})


class RuleEntry(BaseModel):
    model_config = ConfigDict(frozen=True)
    index: int
    kind: str
    text: str
    line: int
    status: str
    contradiction: bool
    by_rules: list[int] = []
    unknown_reason: str | None = None
    detail: str = ""
    witness: list[str] = []


class GoalEntry(BaseModel):
    model_config = ConfigDict(frozen=True)
    index: int
    text: str
    line: int
    within: int
    status: str  # loophole | no_loophole_within_bound | unknown
    summary: str
    unknown_reason: str | None = None
    sequence: list[str] = []
    replayed: bool | None = None
    assumptions: list[str] = []


class PolicyReport(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)
    schema_: str = Field(default=SCHEMA, alias="schema")
    qedra_version: str = __version__
    generated_at: str
    file: str
    policy: str
    target: str
    bound: int
    nothing_allowed: bool | None
    rules: list[RuleEntry]
    goals: list[GoalEntry]
    unmentioned_fields: list[str]
    unmentioned_currencies: list[str]
    missing_facts: list[str] = []  # allowlists / rates the policy uses but the analysis was not given
    seconds: float

    def to_json(self) -> str:
        return self.model_dump_json(indent=2, by_alias=True)

    @property
    def problems(self) -> int:
        """Findings that should fail a CI check: contradictions, loopholes, a policy that allows nothing."""
        return (
            sum(r.contradiction for r in self.rules)
            + sum(g.status == LoopholeStatus.FOUND.value for g in self.goals)
            + (1 if self.nothing_allowed else 0)
        )


def _w(w: Witness | None) -> list[str]:
    return w.describe() if w is not None else []


def analyse(
    cp: CheckedPolicy,
    file: str,
    facts: AnalysisFacts,
    *,
    n_max: int = 8,
    budget: Budget | None = None,
    loopholes: bool = True,
) -> PolicyReport:
    t0 = datetime.now(UTC)
    budget = budget or Budget()
    cons = check_consistency(cp, facts, n_max, budget)
    rules = {r.index: r for r in cp.policy.rules}
    rule_entries = [
        RuleEntry(
            index=r.rule,
            kind=r.kind.value,
            text=r.text,
            line=rules[r.rule].span.line,
            status=r.status.value,
            contradiction=r.is_contradiction,
            by_rules=list(r.by_rules),
            unknown_reason=r.unknown_reason.value if r.unknown_reason else None,
            detail=r.detail,
            witness=_w(r.witness),
        )
        for r in cons.rules
    ]
    goals = []
    if loopholes:
        for i, g in enumerate(cp.policy.goals):
            res = find_loophole(cp, facts, i, budget)
            goals.append(
                GoalEntry(
                    index=i,
                    text=g.text,
                    line=g.span.line,
                    within=res.within,
                    status=res.status.value,
                    summary=res.summary,
                    unknown_reason=res.unknown_reason.value if res.unknown_reason else None,
                    sequence=_w(res.witness),
                    replayed=res.replay.ok if res.replay else None,
                    assumptions=list(res.assumptions),
                )
            )
    cov = coverage(cp)
    used = set(re.findall(r'allowlist\("([^"]+)"\)', "\n".join(r.text for r in cp.policy.rules)))
    missing = [f"allowlist {n!r}" for n in sorted(used) if n not in facts.allowlists]
    return PolicyReport(
        missing_facts=missing,
        generated_at=t0.isoformat(timespec="seconds"),
        file=file,
        policy=cp.policy.name,
        target=f"{cp.policy.target_kind.value} {cp.policy.target}",
        bound=cons.bound,
        nothing_allowed=cons.nothing_allowed,
        rules=rule_entries,
        goals=goals,
        unmentioned_fields=list(cov.unmentioned_fields),
        unmentioned_currencies=list(cov.unmentioned_currencies),
        seconds=round((datetime.now(UTC) - t0).total_seconds(), 2),
    )


def to_markdown(r: PolicyReport) -> str:
    out = [
        f"# QEDRA policy analysis: `{r.policy}` ({r.target})",
        "",
        f"File `{r.file}`. QEDRA {r.qedra_version}, {r.generated_at}, {r.seconds} s.",
        "",
    ]
    if r.missing_facts:
        out += [
            f"**Missing facts: {', '.join(r.missing_facts)}.** The runtime holds every action that needs one "
            "(fail closed), and the results below assume that; pass them with `--facts`.",
            "",
        ]
    if r.nothing_allowed:
        out += [f"**No action can ever be allowed** (within {r.bound} prior actions).", ""]
    out += [f"## Rules (consistency within {r.bound} prior actions)", ""]
    for x in r.rules:
        mark = "CONTRADICTION: " if x.contradiction else ""
        out.append(
            f"- line {x.line}: `{x.text}`: {mark}**{x.status}**"
            + (f" (by rules {x.by_rules})" if x.by_rules else "")
            + (f" ({x.unknown_reason}: {x.detail})" if x.status == RuleStatus.UNKNOWN.value else "")
        )
        out.extend(f"    - {s}" for s in x.witness)
    out += ["", "## Goals (loophole search)", ""]
    if not r.goals:
        out.append('- No goals stated: loophole search needs `goal "..." within N actions ensure <condition>`.')
    for g in r.goals:
        out.append(f'- line {g.line}: "{g.text}": **{g.summary}**')
        if g.sequence:
            out.append(f"  - every rule allows this sequence (replayed through the runtime: {g.replayed}):")
            out.extend(f"    - {s}" for s in g.sequence)
    out += [
        "",
        "## Coverage gaps",
        "",
        f"- Fields no rule mentions: {', '.join(r.unmentioned_fields) or 'none'}",
        f"- Currencies no rule mentions: {', '.join(r.unmentioned_currencies) or 'none'}",
        "",
    ]
    return "\n".join(out)


def to_sarif_results(r: PolicyReport, uri: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(rules, results) for contradictions and loopholes; UNKNOWN goals are notes. Merge into one SARIF run."""
    rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []

    def add(rid: str, desc: str, level: str, msg: str, line: int) -> None:
        rules.setdefault(rid, {"id": rid, "name": rid, "shortDescription": {"text": desc}})
        results.append(
            {
                "ruleId": rid,
                "level": level,
                "message": {"text": msg[:2000]},
                "locations": [
                    {"physicalLocation": {"artifactLocation": {"uri": uri}, "region": {"startLine": max(line, 1)}}}
                ],
            }
        )

    for x in r.rules:
        if x.contradiction:
            add(
                "plx-contradiction",
                "A rule that can never take effect",
                "error",
                f"Rule `{x.text}` is {x.status}" + (f" (overridden by rules {x.by_rules})" if x.by_rules else ""),
                x.line,
            )
    for g in r.goals:
        if g.status == LoopholeStatus.FOUND.value:
            add(
                "plx-loophole",
                "A sequence every rule allows breaks a stated goal",
                "error",
                f'Goal "{g.text}": {g.summary}. Sequence: ' + " | ".join(g.sequence),
                g.line,
            )
        elif g.status == LoopholeStatus.UNKNOWN.value:
            add(
                "plx-goal-unknown",
                "A goal QEDRA could not decide",
                "note",
                f'Goal "{g.text}": {g.summary}. Not checked; not safe.',
                g.line,
            )
    if r.nothing_allowed:
        add("plx-nothing-allowed", "The policy allows no action", "error", "No action can ever be allowed", 1)
    return list(rules.values()), results


def sarif(reports: list[tuple[PolicyReport, str]]) -> dict[str, Any]:
    rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for rep, uri in reports:
        rs, res = to_sarif_results(rep, uri)
        for x in rs:
            rules.setdefault(x["id"], x)
        results += res
    ids = list(rules)
    for x in results:
        x["ruleIndex"] = ids.index(x["ruleId"])
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "QEDRA policy analysis",
                        "version": __version__,
                        "informationUri": "https://github.com/Lushegs01/Qedra",
                        "rules": list(rules.values()),
                    }
                },
                "results": results,
            }
        ],
    }


def relpath(p: Path, root: Path) -> str:
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


class BindingNotFoundError(ValueError):
    pass


def checked_policy(
    source: str, *, tools: Any = None, overlay: Any = None, binding: Binding | None = None
) -> CheckedPolicy:
    """Parse and type-check ``source`` against a binding: given directly, or imported from an MCP/OpenAPI document
    (``tools``) with an optional money/PII ``overlay``. Raises PlxSyntaxError / PlxTypeError / BindingNotFoundError."""
    from qedra.adapters.payments.schema_import import import_mcp_tools, import_openapi, parse_overlay  # noqa: PLC0415

    pol = parse_one(source)
    if binding is not None:
        return check(pol, binding)
    if tools is None:
        raise BindingNotFoundError("give a tool schema (MCP tools or OpenAPI) or a binding")
    ov = parse_overlay(overlay) if overlay else None
    reps = import_openapi(tools, ov) if isinstance(tools, dict) and "openapi" in tools else import_mcp_tools(tools, ov)
    found = {r.tool: r.binding for r in reps}
    if pol.target not in found:
        raise BindingNotFoundError(f"policy targets {pol.target!r}; the schema defines {sorted(found)}")
    return check(pol, found[pol.target])
