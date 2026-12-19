"""Turn a checked policy into review findings, each backed by evidence the solver and the runtime produced.

* **Loopholes**: for every goal (a limit the SOP states), a sequence of actions every rule allows that breaks it,
  replayed through the real Guard runtime. For each one the review also proposes a fix (the goal enforced as a deny
  rule) and re-runs the loophole search on the fixed policy, so a fix is reported as verified only when the solver
  finds no loophole within the same bound.
* **Rule problems**: contradictions (a rule that can never take effect), and rules that never fire alone.
* **Gaps**: SOP requirements PLX could not express, fields no rule mentions, facts the policy needs but were not
  supplied, goals that are prose only.

Nothing here is an LLM: drafting (optional, before this) is the only step that uses one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from qedra import __version__
from qedra.core.analysis.policy import (
    DEFAULT_CONSISTENCY_N,
    AnalysisFacts,
    Budget,
    GoalResult,
    LoopholeStatus,
    RuleStatus,
    Witness,
    check_consistency,
    coverage,
    find_loophole,
)
from qedra.core.models.money import Money
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import CheckedPolicy, check

Severity = Literal["high", "medium", "low", "info"]
SEVERITY_ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2, "info": 3}
_ITEM = re.compile(r"^\s*(deny|require_approval|allow|goal|allow_self_approval|\})")


@dataclass(frozen=True)
class Step:
    index: int
    t_seconds: int
    actor: str
    role: str | None
    fields: list[tuple[str, str]]  # (field, human-readable value)
    decision: str  # what Guard decided when the sequence was replayed: ALLOW / HOLD / DENY


@dataclass(frozen=True)
class Fix:
    rule: str  # PLX text of the proposed rule
    verified: bool | None  # True: no loophole within the bound after the fix; False: still one; None: not checkable
    detail: str


@dataclass(frozen=True)
class Finding:
    id: str
    severity: Severity
    kind: str  # loophole | contradiction | nothing_allowed | redundant | unknown | gap | uncovered | ambiguity
    title: str
    detail: str
    line: int | None = None
    rule_text: str | None = None
    steps: list[Step] = field(default_factory=list)
    replayed: bool | None = None
    totals: list[str] = field(default_factory=list)
    fix: Fix | None = None
    assumptions: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class GoalStatus:
    text: str
    line: int
    within: int
    status: str  # loophole | no_loophole_within_bound | unknown | prose_only
    summary: str


@dataclass
class Review:
    company: str
    policy_name: str
    target: str
    policy_source: str
    generated_at: str
    qedra_version: str
    bound_rules: int
    findings: list[Finding]
    goals: list[GoalStatus]
    rules_total: int
    sop_excerpt: str | None = None
    controls_excerpt: str | None = None
    drafted_by: str | None = None  # "LLM draft (model, cost)" when the PLX came from the SOP
    seconds: float = 0.0
    notes: list[str] = field(default_factory=list)

    def count(self, severity: str) -> int:
        return sum(f.severity == severity for f in self.findings)

    @property
    def loopholes(self) -> list[Finding]:
        return [f for f in self.findings if f.kind == "loophole"]


# ---- formatting ------------------------------------------------------------------------------------------------------


def fmt_money(m: Money) -> str:
    major = Decimal(m.minor).scaleb(-m.asset.decimals)
    q = f"{major:,.{m.asset.decimals}f}" if m.asset.decimals else f"{major:,}"
    return f"{q} {m.asset.code}"


def _money_of(name: str, args: dict[str, Any], binding: Binding) -> Money | None:
    spec = binding.fields.get(name)
    if spec is None or spec.kind is not FieldKind.MONEY or name not in args:
        return None
    code = next(iter(spec.assets)) if len(spec.assets) == 1 else str(args.get(spec.currency_field or "", ""))
    try:
        raw = args[name]
        if spec.amount_format is AmountFormat.MINOR:
            return Money.from_minor(int(str(raw)), code)
        return Money.of(str(raw), code)
    except (ValueError, TypeError):
        return None


def _steps(
    w: Witness, decisions: tuple[Any, ...] | None, binding: Binding, shown: set[str]
) -> tuple[list[Step], list[str]]:
    steps: list[Step] = []
    totals: dict[tuple[str, str], int] = {}
    t0 = w.actions[0].action.timestamp if w.actions else datetime.now(UTC)
    currency_fields = {f.currency_field for f in binding.fields.values() if f.currency_field}
    for i, wa in enumerate(w.actions):
        a = wa.action
        fields: list[tuple[str, str]] = []
        for name, spec in binding.fields.items():
            if spec.kind is FieldKind.JSON or name not in a.arguments:
                continue
            if spec.kind is not FieldKind.MONEY and name not in shown:
                continue  # a field no rule or goal reads cannot change the outcome
            m = a.money.get(name) or _money_of(name, dict(a.arguments), binding)
            if m is not None:
                fields.append((name, fmt_money(m)))
                totals[(name, m.asset.code)] = totals.get((name, m.asset.code), 0) + m.minor
            elif name not in currency_fields:
                fields.append((name, str(a.arguments[name])))
        dec = decisions[i].value if decisions is not None and i < len(decisions) else wa.expected.value
        role = wa.context.user.role if wa.context.user else None
        steps.append(Step(i + 1, int((a.timestamp - t0).total_seconds()), a.actor.id, role, fields, str(dec)))
    sums = [f"{name}: {fmt_money(Money.from_minor(minor, code))} in total" for (name, code), minor in totals.items()]
    return steps, sums


def _ensure_source(source: str, goal_line: int) -> str | None:
    """The text after ``ensure`` of the goal starting on ``goal_line`` (1-based), up to the next policy item."""
    lines = source.splitlines()
    buf: list[str] = []
    for j in range(goal_line - 1, len(lines)):
        line = re.sub(r"//.*$", "", lines[j])
        if j > goal_line - 1 and _ITEM.match(line):
            break
        buf.append(line)
    text = " ".join(buf)
    m = re.search(r"\bensure\b(.*)$", text, re.S)
    return " ".join(m.group(1).split()) if m and m.group(1).strip() else None


def _with_rule(source: str, rule: str) -> str:
    """``source`` with ``rule`` added as the last item of its (single) policy."""
    idx = source.rstrip().rfind("}")
    return source[:idx].rstrip() + f"\n  {rule}\n" + source[idx:]


def _verify_fix(cp: CheckedPolicy, source: str, goal_index: int, facts: AnalysisFacts, budget: Budget) -> Fix | None:
    g = cp.policy.goals[goal_index]
    ensure = _ensure_source(source, g.span.line)
    if ensure is None:
        return None
    label = g.text.replace('"', "'")
    rule = f'deny "enforce goal: {label}" when not ({ensure})'
    try:
        fixed = check(parse_one(_with_rule(source, rule)), cp.binding)
    except Exception as e:  # the goal's condition cannot be read as a rule (e.g. it uses a goal-only construct)
        return Fix(rule, None, f"could not be checked as a rule: {e}")
    res = find_loophole(fixed, facts, goal_index, budget)
    if res.status is LoopholeStatus.NONE_WITHIN:
        return Fix(rule, True, f"with this rule added, the solver finds no loophole within {res.within} actions")
    if res.status is LoopholeStatus.FOUND:
        return Fix(rule, False, "a loophole remains with this rule added; the limit needs a different rule")
    return Fix(rule, None, f"the re-check was inconclusive ({res.unknown_reason}: {res.detail})")


def _loophole_finding(  # noqa: PLR0917
    n: int, cp: CheckedPolicy, source: str, res: GoalResult, facts: AnalysisFacts, budget: Budget
) -> Finding:
    g = cp.policy.goals[res.goal]
    assert res.witness is not None  # noqa: S101 - FOUND carries a witness
    shown = set(re.findall(r"\b(?:call|prev)\.([A-Za-z_][A-Za-z0-9_]*)", source))
    steps, totals = _steps(res.witness, res.replay.decisions if res.replay else None, cp.binding, shown)
    k = len(steps)
    detail = (
        f'The written limit "{g.text}" can be broken by {k} action{"s" if k != 1 else ""} that every rule in the '
        "policy lets through. The solver found the sequence below, and the QEDRA runtime replayed it with the same "
        "decisions, so this is a concrete example, not a warning."
    )
    return Finding(
        id=f"L-{n}",
        severity="high",
        kind="loophole",
        title=f"Loophole: {g.text}",
        detail=detail,
        line=g.span.line,
        steps=steps,
        replayed=res.replay.ok if res.replay else None,
        totals=totals,
        fix=_verify_fix(cp, source, res.goal, facts, budget),
        assumptions=list(res.assumptions),
    )


def review(  # noqa: PLR0912 - one branch per kind of finding
    cp: CheckedPolicy,
    *,
    source: str | None = None,
    company: str,
    facts: AnalysisFacts | None = None,
    n_max: int = DEFAULT_CONSISTENCY_N,
    budget: Budget | None = None,
    uncovered: list[str] | None = None,
    ambiguities: list[str] | None = None,
    missing_facts: list[str] | None = None,
    sop_excerpt: str | None = None,
    controls_excerpt: str | None = None,
    drafted_by: str | None = None,
) -> Review:
    t0 = datetime.now(UTC)
    source = source if source is not None else cp.policy.source  # the full text the spans' line numbers refer to
    facts = facts or AnalysisFacts()
    budget = budget or Budget()
    findings: list[Finding] = []
    goals: list[GoalStatus] = []
    n_loop = 0
    for i, g in enumerate(cp.policy.goals):
        if g.ensure is None:
            goals.append(GoalStatus(g.text, g.span.line, g.within, "prose_only", "not machine-checkable"))
            findings.append(Finding(f"G-{i + 1}", "medium", "gap", f"Limit stated in words only: {g.text}",
                                    "This goal has no `ensure` condition, so nothing can check it.",
                                    line=g.span.line))  # fmt: skip
            continue
        res = find_loophole(cp, facts, i, budget)
        goals.append(GoalStatus(g.text, g.span.line, res.within, res.status.value, res.summary))
        if res.status is LoopholeStatus.FOUND:
            n_loop += 1
            findings.append(_loophole_finding(n_loop, cp, source, res, facts, budget))
        elif res.status is LoopholeStatus.UNKNOWN:
            findings.append(Finding(f"U-{i + 1}", "low", "unknown", f"Could not settle: {g.text}",
                                    f"The loophole search was inconclusive ({res.unknown_reason}: {res.detail}). "
                                    "Treat this limit as unverified.", line=g.span.line))  # fmt: skip
    cons = check_consistency(cp, facts, n_max, budget)
    rules = {r.index: r for r in cp.policy.rules}
    if cons.nothing_allowed:
        findings.append(Finding("P-1", "high", "nothing_allowed", "No payment can ever be allowed",
                                f"Within {cons.bound} prior actions, every possible action is denied or held. The "
                                "policy would stop all payouts.", line=None))  # fmt: skip
    for r in cons.rules:
        line = rules[r.rule].span.line
        if r.is_contradiction:
            why = (
                f"it is always overridden by the deny rule(s) on line(s) "
                f"{', '.join(str(rules[b].span.line) for b in r.by_rules)}"
                if r.status is RuleStatus.SHADOWED
                else "its condition can never be true"
            )
            findings.append(Finding(f"C-{r.rule + 1}", "medium", "contradiction",
                                    f"Rule never takes effect (line {line})",
                                    f"This rule can never change a decision: {why}. Whatever it was meant to enforce "
                                    "is not enforced.", line=line, rule_text=r.text))  # fmt: skip
        elif r.status is RuleStatus.REDUNDANT:
            findings.append(Finding(f"R-{r.rule + 1}", "low", "redundant", f"Redundant rule (line {line})",
                                    "Another rule always fires with this one, so it adds nothing. Harmless, but a sign "
                                    "the intent may differ from what is written.", line=line,
                                    rule_text=r.text))  # fmt: skip
        elif r.status is RuleStatus.UNKNOWN:
            findings.append(Finding(f"U-r{r.rule + 1}", "info", "unknown", f"Rule not fully analysed (line {line})",
                                    f"{r.unknown_reason.value if r.unknown_reason else 'unknown'}: {r.detail}",
                                    line=line, rule_text=r.text))  # fmt: skip
    for n, text in enumerate(uncovered or [], 1):
        findings.append(Finding(f"S-{n}", "medium", "uncovered", "SOP requirement not enforced",
                                f"The SOP says: {text} PLX cannot express this, so Guard would not enforce it; it "
                                "needs a process control or a product change.", line=None))  # fmt: skip
    for n, text in enumerate(ambiguities or [], 1):
        findings.append(Finding(f"A-{n}", "low", "ambiguity", "SOP sentence open to more than one reading", text))
    cov = coverage(cp)
    if cov.unmentioned_fields:
        findings.append(Finding("V-1", "info", "gap", "Payment fields no rule checks",
                                "No rule looks at: " + ", ".join(cov.unmentioned_fields) + ". Confirm none of them "
                                "can change where money goes or how much moves."))  # fmt: skip
    if cov.unmentioned_currencies:
        findings.append(Finding("V-2", "medium", "gap", "Currencies no rule limits",
                                "The tool accepts " + ", ".join(cov.unmentioned_currencies) + " but no rule mentions "
                                "them, so payments in those currencies are only bound by the default."))  # fmt: skip
    for n, text in enumerate(missing_facts or [], 1):
        findings.append(Finding(f"F-{n}", "info", "gap", "Fact not supplied for the analysis",
                                f"The policy uses {text}, which was not given. The runtime holds every payment that "
                                "needs it (fail closed); the results assume that."))  # fmt: skip
    findings.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.id))
    return Review(
        company=company,
        policy_name=cp.policy.name,
        target=f"{cp.policy.target_kind.value} {cp.policy.target}",
        policy_source=source,
        generated_at=t0.isoformat(timespec="seconds"),
        qedra_version=__version__,
        bound_rules=cons.bound,
        findings=findings,
        goals=goals,
        rules_total=len(cp.policy.rules),
        sop_excerpt=sop_excerpt,
        controls_excerpt=controls_excerpt,
        drafted_by=drafted_by,
        seconds=round((datetime.now(UTC) - t0).total_seconds(), 2),
    )
