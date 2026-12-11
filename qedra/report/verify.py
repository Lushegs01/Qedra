"""Verify scan reports (spec 6.7). The JSON document is the source of truth; Markdown, HTML and SARIF are views of it.

Nothing is added in rendering: every verdict, scope and PoC shown comes from the scan's own results, and what was
NOT checked (templates that do not apply, UNKNOWNs and their reasons) is listed as prominently as the findings.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from qedra import __version__
from qedra.adapters.evm_code.fix import FixReport
from qedra.adapters.evm_code.harness import POC_FILE
from qedra.adapters.evm_code.ingest import ContractModel
from qedra.adapters.evm_code.scan import PropertyResult, ScanReport

SCHEMA = "qedra.verify-report/1"


class Step(BaseModel):
    model_config = ConfigDict(frozen=True)
    sender: str
    call: str  # "Contract.function(types)(args)" as the checker reported it
    english: str


class PropertyEntry(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    statement: str
    economic: bool
    applies: bool | None
    outcome: str  # PROVEN | VIOLATED | UNKNOWN
    unknown_reason: str | None = None
    checker: str
    detail: str
    scope: dict[str, Any] | None = None  # machine-readable Scope of a PROVEN (spec 5.1)
    poc_test: str | None = None
    poc_steps: list[Step] = []
    attack_source: str | None = None


class FixEntry(BaseModel):
    model_config = ConfigDict(frozen=True)
    finding: str
    source: str  # "supplied" | "llm"
    explanation: str
    diff: str
    applied: bool
    compiles: bool
    poc_passes: bool
    recheck_outcome: str | None
    recheck_detail: str
    verified: bool  # True only when the re-check PROVED the property (FixReport.verified)
    error: str | None = None


class Location(BaseModel):
    model_config = ConfigDict(frozen=True)
    path: str
    line: int
    contract: str = ""


class VerifyReport(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)
    schema_: str = Field(default=SCHEMA, alias="schema")
    qedra_version: str = __version__
    generated_at: str
    project: str
    fixture: str
    system: list[Location]  # the contracts under test (declaration lines), used for SARIF locations
    properties: list[PropertyEntry]
    poc_source: str | None = None  # the Foundry test file holding every reproduced PoC (test_QEDRA_*)
    fix: FixEntry | None = None
    seconds: float
    cost_usd: str
    removed_tests: list[str]
    excluded_from_symbolic: list[str]

    def to_json(self) -> str:
        return self.model_dump_json(indent=2, by_alias=True)

    def counts(self) -> dict[str, int]:
        out = {"PROVEN": 0, "VIOLATED": 0, "UNKNOWN": 0}
        for p in self.properties:
            if p.applies is not False:
                out[p.outcome] += 1
        return out


def _english(sender: str, call: str) -> str:
    who = "the attacker contract" if "Contract" in sender else "the attacker"
    m = re.match(r"^(?:[^:]*:)?(\w+)\.(\w+)\(([^)]*)\)(?:\((.*)\))?$", call)
    if not m:
        return f"{who} calls {call}"
    contract, fn, _types, args = m.groups()
    args = re.sub(r" \[[^\]]*\]", "", args or "")  # drop forge's "[1.49e4]" magnitude hints
    return f"{who} calls {contract}.{fn}({args})"


def _entry(r: PropertyResult) -> PropertyEntry:
    v = r.verdict
    steps = [
        Step(sender=s.sender, call=s.note, english=_english(s.sender, s.note)) for s in (r.poc.steps if r.poc else ())
    ]
    return PropertyEntry(
        id=r.template.id,
        statement=r.template.statement,
        economic=r.template.economic,
        applies=r.applies,
        outcome=v.outcome.value,
        unknown_reason=v.unknown_reason.value if v.unknown_reason else None,
        checker=r.checker,
        detail=v.detail,
        scope=v.scope.model_dump(mode="json") if v.scope else None,
        poc_test=r.poc.test_name if r.poc else None,
        poc_steps=steps,
        attack_source=r.attack_source,
    )


def _system(project: Path, model: ContractModel) -> list[Location]:
    out = []
    for c in model.system_contracts():
        f = project / c.source
        line = 1
        if f.is_file():
            for i, text in enumerate(f.read_text(errors="replace").splitlines(), 1):
                if re.match(rf"^\s*(abstract\s+)?contract\s+{re.escape(c.name)}\b", text):
                    line = i
                    break
        out.append(Location(path=c.source, line=line, contract=c.name))
    return out


def fix_entry(rep: FixReport, source: str) -> FixEntry:
    return FixEntry(
        finding=rep.finding,
        source=source,
        explanation=rep.explanation,
        diff=rep.diff,
        applied=rep.applied,
        compiles=rep.compiles,
        poc_passes=rep.poc_passes,
        recheck_outcome=rep.recheck_outcome,
        recheck_detail=rep.recheck_detail,
        verified=rep.verified,
        error=rep.error,
    )


def build(
    project: Path,
    model: ContractModel,
    scan: ScanReport,
    *,
    fix: FixEntry | None = None,
    project_label: str | None = None,
) -> VerifyReport:
    poc = None
    if scan.workspace is not None and (scan.workspace / POC_FILE).is_file():
        poc = (scan.workspace / POC_FILE).read_text()
    return VerifyReport(
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        project=project_label or project.name,
        fixture=scan.fixture,
        system=_system(project, model),
        properties=[_entry(r) for r in scan.results],
        poc_source=poc,
        fix=fix,
        seconds=round(scan.seconds, 1),
        cost_usd=str(scan.cost_usd.quantize(Decimal("0.0001"))),
        removed_tests=list(scan.removed_tests),
        excluded_from_symbolic=list(scan.excluded_from_symbolic),
    )


# ---- Markdown ---------------------------------------------------------------------------------------------------

_BADGE = {"PROVEN": "PROVEN", "VIOLATED": "VIOLATED", "UNKNOWN": "UNKNOWN"}


def _scope_line(scope: dict[str, Any]) -> str:
    keys = ("max_sequence_length", "max_call_depth", "max_loop_iterations", "solver", "solver_version")
    parts = [f"{k}={scope.get(k)}" for k in keys if scope.get(k) is not None]
    assumptions = ", ".join(a.get("name", "?") for a in scope.get("assumptions", []))
    return "; ".join(parts) + (f"; assumes: {assumptions}" if assumptions else "")


def to_markdown(r: VerifyReport) -> str:
    c = r.counts()
    out = [
        f"# QEDRA Verify report: {r.project} ({r.fixture})",
        "",
        f"QEDRA {r.qedra_version}, generated {r.generated_at}. Time {r.seconds} s, LLM cost ${r.cost_usd}.",
        "",
        f"**{c['VIOLATED']} VIOLATED, {c['PROVEN']} PROVEN, {c['UNKNOWN']} UNKNOWN** among the properties that apply.",
        "UNKNOWN never means safe: it means QEDRA could not decide the property (reason given).",
        "",
        "## Findings",
        "",
    ]
    applicable = [p for p in r.properties if p.applies is not False]
    for p in sorted(applicable, key=lambda p: ("VIOLATED", "PROVEN", "UNKNOWN").index(p.outcome)):
        out.append(f"### {_BADGE[p.outcome]}: `{p.id}`{' (economic)' if p.economic else ''}")
        out.append("")
        out.append(f"> {p.statement}")
        out.append("")
        out.append(f"- Checker: {p.checker}")
        if p.unknown_reason:
            out.append(f"- Reason: `{p.unknown_reason}`")
        if p.detail:
            out.append(f"- Detail: {p.detail}")
        if p.scope:
            out.append(f"- Scope: {_scope_line(p.scope)}")
        if p.poc_steps:
            out.append(f"- Reproducing PoC: `{p.poc_test}` in `{POC_FILE}` (fails while the bug is present)")
            out.append("")
            out.extend(f"  {i}. {s.english}" for i, s in enumerate(p.poc_steps, 1))
        out.append("")
    if r.fix:
        f = r.fix
        out += [
            "## Fix",
            "",
            f"Finding `{f.finding}`, fix {'supplied by a person' if f.source == 'supplied' else 'proposed by an LLM'}.",
            "",
            f.explanation,
            "",
            "```diff",
            f.diff.rstrip(),
            "```",
            "",
            f"- Applied: {f.applied}; compiles: {f.compiles}; the finding's PoC now passes: {f.poc_passes}",
            f"- Re-check of the property on the fixed code: **{f.recheck_outcome}** ({f.recheck_detail})",
            f"- Fix verified (re-check PROVEN): **{f.verified}**",
        ]
        if f.error:
            out.append(f"- Error: {f.error}")
        out.append("")
    not_applied = [p.id for p in r.properties if p.applies is False]
    out += ["## What was NOT checked", ""]
    out.append(f"- Templates that do not apply to this deployment: {', '.join(not_applied) or 'none'}")
    out.append("- Every UNKNOWN above. Properties nobody proposed are not checked at all (spec 2A).")
    if r.excluded_from_symbolic:
        out.append(f"- Excluded from symbolic checking: {', '.join(r.excluded_from_symbolic)}")
    out.append("")
    return "\n".join(out)


# ---- HTML -------------------------------------------------------------------------------------------------------

_COLOUR = {"PROVEN": "#1a7f37", "VIOLATED": "#cf222e", "UNKNOWN": "#9a6700"}


def to_html(r: VerifyReport) -> str:
    e = html.escape
    rows = []
    for p in r.properties:
        if p.applies is False:
            continue
        tip = e(_scope_line(p.scope)) if p.scope else e(p.unknown_reason or "")
        steps = "".join(f"<li>{e(s.english)}</li>" for s in p.poc_steps)
        rows.append(
            f'<tr><td><span class="b" style="background:{_COLOUR[p.outcome]}" title="{tip}">{p.outcome}</span></td>'
            f"<td><code>{e(p.id)}</code><br><small>{e(p.statement)}</small></td><td>{e(p.checker)}</td>"
            f"<td>{e(p.detail)}{f'<ol>{steps}</ol>' if steps else ''}</td></tr>"
        )
    fix = ""
    if r.fix:
        f = r.fix
        fix = (
            f"<h2>Fix</h2><p>{e(f.explanation)}</p><pre>{e(f.diff)}</pre><p>PoC passes after fix: {f.poc_passes}. "
            f"Re-check: <b>{e(str(f.recheck_outcome))}</b> ({e(f.recheck_detail)}). Verified: <b>{f.verified}</b></p>"
        )
    poc = f"<h2>PoC ({POC_FILE})</h2><pre>{e(r.poc_source)}</pre>" if r.poc_source else ""
    c = r.counts()
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>QEDRA Verify: {e(r.project)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#1f2328}}
table{{border-collapse:collapse;width:100%}}td{{border-top:1px solid #d0d7de;padding:.5rem;vertical-align:top}}
.b{{color:#fff;border-radius:4px;padding:2px 6px;font-weight:600;font-size:.8rem}}pre{{background:#f6f8fa;padding:1rem;
overflow:auto}}</style></head><body>
<h1>QEDRA Verify: {e(r.project)} ({e(r.fixture)})</h1>
<p>{c["VIOLATED"]} VIOLATED, {c["PROVEN"]} PROVEN, {c["UNKNOWN"]} UNKNOWN.
UNKNOWN never means safe. Hover a badge for its
scope or reason. QEDRA {e(r.qedra_version)}, {e(r.generated_at)}, {r.seconds} s, LLM cost ${e(r.cost_usd)}.</p>
<table>{"".join(rows)}</table>{fix}{poc}</body></html>
"""


_TOKEN_CALLS = {"approve", "transfer", "transferFrom", "mint", "burn", "deal"}


def _target(r: VerifyReport, p: PropertyEntry) -> Location | None:
    """Where a finding is anchored: the first system contract the PoC calls with something other than a plain token
    move (the vault, not the token it holds). If the PoC only moves tokens (a donation), the first system contract
    the PoC does not use as a token. None: no PoC, or no such contract."""
    by_name = {loc.contract: loc for loc in r.system if loc.contract}
    tokens: set[str] = set()
    for s in p.poc_steps:
        m = re.match(r"^(?:[^:]*:)?(\w+)\.(\w+)\(", s.call)
        if not m or m.group(1) not in by_name:
            continue
        if m.group(2) not in _TOKEN_CALLS:
            return by_name[m.group(1)]
        tokens.add(m.group(1))
    if tokens:
        return next((loc for loc in r.system if loc.contract and loc.contract not in tokens), None)
    return None


# ---- SARIF 2.1.0 ------------------------------------------------------------------------------------------------

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"


def to_sarif(r: VerifyReport, *, uri_prefix: str = "") -> dict[str, Any]:
    """VIOLATED → error results; UNKNOWN → note results (kind "review"); PROVEN → kind "pass". Locations point at the
    contracts under test; the PoC is attached in the message and properties."""
    rules = [
        {
            "id": p.id,
            "name": p.id,
            "shortDescription": {"text": p.statement[:200]},
            "fullDescription": {"text": p.statement},
            "properties": {"economic": p.economic},
        }
        for p in r.properties
        if p.applies is not False
    ]
    default = r.system[0] if r.system else Location(path=r.fixture, line=1)

    def location(p: PropertyEntry) -> list[dict[str, Any]]:
        loc = _target(r, p) or default
        art = {"artifactLocation": {"uri": uri_prefix + loc.path}, "region": {"startLine": loc.line}}
        return [{"physicalLocation": art}]

    results = []
    for i, p in enumerate(x for x in r.properties if x.applies is not False):
        steps = "; ".join(s.english for s in p.poc_steps)
        if p.outcome == "VIOLATED":
            msg, level, kind = f"VIOLATED: {p.statement} PoC {p.poc_test}: {steps}".strip(), "error", "fail"
        elif p.outcome == "UNKNOWN":
            msg, level, kind = f"UNKNOWN ({p.unknown_reason}): {p.statement} Not proven; not safe.", "note", "review"
        else:
            msg, level, kind = f"PROVEN within scope: {p.statement}", "none", "pass"
        res: dict[str, Any] = {
            "ruleId": p.id,
            "ruleIndex": i,
            "kind": kind,
            "level": level,
            "message": {"text": msg[:2000]},
            "locations": location(p),
            "properties": {"checker": p.checker, "scope": p.scope, "unknown_reason": p.unknown_reason},
        }
        if kind == "fail":
            res["partialFingerprints"] = {"qedraProperty/v1": f"{r.fixture}:{p.id}"}
        results.append(res)
    return {
        "$schema": SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "QEDRA Verify",
                        "version": r.qedra_version,
                        "informationUri": "https://github.com/Lushegs01/Qedra",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }
