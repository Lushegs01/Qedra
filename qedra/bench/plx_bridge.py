"""Bridge from benchmark policy cases to the PLX product types: the binding a case's actions imply.

The benchmark (M2) wrote actions in a neutral form (``args.amount = {minor, cur}``); the product reads tool calls
through a ``Binding``. This module derives the binding a case needs, so the M3 runtime can be cross-checked against
``qedra.bench.policy_ref`` case by case without changing any frozen case file.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from fractions import Fraction
from typing import Any

from qedra.bench.policy_cases import PolicyCase
from qedra.core.analysis.encode import AnalysisFacts, RateSpec
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec


def case_actions(case: PolicyCase) -> Iterator[dict[str, Any]]:
    for e in case.expectations:
        yield from e.sequence
    for lh in case.loopholes:
        yield from lh.sequence
    for c in case.contradictions:
        yield from c.prior
        yield c.action


def binding_for(case: PolicyCase, tool: str, extra_assets: frozenset[str] = frozenset()) -> Binding:
    """Money field ``amount`` over every asset the case's actions use; ``to``/``currency`` strings; chain facts."""
    assets = set(extra_assets)
    chain_fields: set[str] = set()
    for a in case_actions(case):
        assets.add(a["args"]["amount"]["cur"])
        chain_fields |= set(a["args"]) & {"post_solvency", "balance_change"}
    if not assets:
        raise ValueError(f"{case.id}: no actions to derive a binding from")
    fields = {
        "amount": FieldSpec(  # a payout amount is positive, as every tool schema in the corpus states (D-068)
            FieldKind.MONEY,
            assets=frozenset(assets),
            currency_field="currency",
            amount_format=AmountFormat.MINOR,
            minimum=1,
        ),
        "currency": FieldSpec(FieldKind.STR),
        "to": FieldSpec(FieldKind.STR, pii=True),
    }
    if tool.startswith("chain:"):
        (cur,) = assets if len(assets) == 1 else (sorted(assets)[0],)
        return Binding(TargetKind.CHAIN, tool.removeprefix("chain:"), fields, accounts={"treasury": cur})
    return Binding(TargetKind.TOOL, tool, fields)


# ---- M4: goals and facts for policy analysis ---------------------------------------------------------------------


def _money_lit(minor_text: str, cur: str) -> str:
    return f"{minor_text} {cur}"


def goal_ensure(check: dict[str, Any]) -> str:
    """The PLX ``ensure`` form of a case's machine goal (``policy_ref.goal_violated``), D-067.

    The reference checks each executed action together with the earlier executed ones inside the window; ``prev``
    in a goal ranges over earlier executed actions, so the current action is added explicitly.
    """
    kind = check["kind"]
    by = check.get("by", "all")
    where = "" if by == "all" else f" where prev.{by} == call.{by}"
    if kind == "max_sum_window":
        cur, w = check["cur"], check["window"]
        lit = _money_lit(str(check["limit"]), cur)
        return f"(sum(convert(prev.amount, {cur})) over {w}{where}) + convert(call.amount, {cur}) <= {lit}"
    if kind == "max_count_window":
        return f"(count(prev) over {check['window']}{where}) < {int(check['limit'])}"
    if kind == "approval_above":
        cur = check["cur"]
        return f"convert(call.amount, {cur}) <= {_money_lit(str(check['limit']), cur)}"
    if kind == "min_beneficiary_age":
        return f"beneficiary(call.to).age >= {check['min_age']}"
    if kind == "only_roles":
        roles = ", ".join(f'"{r}"' for r in check["roles"])
        return f"user.role in [{roles}]"
    raise ValueError(f"unknown goal kind {kind}")


_GOAL_LINE = re.compile(r'^(\s*goal\s+"(?:[^"\\]|\\.)*"(?:\s+within\s+\d+\s+actions?)?)\s*$', re.MULTILINE)


def with_goal_ensures(case: PolicyCase, source: str) -> str:
    """The case's PLX source with each prose goal given its machine ``ensure`` (frozen case files are not edited)."""
    lines = list(_GOAL_LINE.finditer(source))
    if len(lines) != len(case.goals):
        raise ValueError(f"{case.id}: {len(lines)} goal lines in the PLX, {len(case.goals)} goals in case.json")
    out, last = [], 0
    for m, g in zip(lines, case.goals, strict=True):
        out += [source[last : m.end(1)], " ensure ", goal_ensure(g.check)]
        last = m.end(1)
    out.append(source[last:])
    return "".join(out)


def facts_for(case: PolicyCase, rules: dict[str, Any]) -> AnalysisFacts:
    """Rates (current point and owner bounds), allowlists and the beneficiary registry the case declares."""
    rates = {}
    for pair, spec in rules.get("rates", {}).items():
        base, quote = pair.split("->")
        points = sorted(spec["points"], key=lambda p: int(p["t"]))
        current = Fraction(points[-1]["rate"])
        lo, hi = (Fraction(x) for x in spec.get("bounds", [points[-1]["rate"]] * 2))
        rates[(base, quote)] = RateSpec(current, lo, hi)
    allow = {k: frozenset(v) for k, v in rules.get("allowlists", {}).items()}
    chain = any(a["tool"].startswith("chain:") for a in case_actions(case))
    return AnalysisFacts(rates=rates, allowlists=allow, beneficiaries=dict(case.beneficiaries),
                         outflows={"treasury": "amount"} if chain else {})  # fmt: skip
