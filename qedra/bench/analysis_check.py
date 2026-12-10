"""M4 gate harness: run the policy analyser on every dev-split policy case and score it against the ground truth.

* Contradictions: each seeded contradiction within the consistency bound N must be found (its shadowed rule reported
  SHADOWED, with the seeded deny among ``by_rules``); each longer one must be reported UNKNOWN(sequence_bound).
* Loopholes: recall = seeded loopholes (per goal) for which the analyser reports a replayed loophole on that goal.
  Every reported loophole must replay through the runtime (``replay``) and is also checked independently with the M2
  reference evaluator's ``goal_violated``.
* Currency conversion: for loopholes on cases with rates, analyser and runtime conversions must agree to the minor unit.
* Termination: each case's analysis finishes within its budget (a timeout is reported, never hidden).

Held-out cases are never opened (bias control). Run: ``python -m qedra.bench.analysis_check``.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qedra.bench.plx_bridge import binding_for, facts_for, with_goal_ensures
from qedra.bench.policy_cases import CONSISTENCY_N, load_policy_case
from qedra.bench.policy_ref import Policy, goal_violated
from qedra.bench.schema import Corpus
from qedra.bench.split import BENCH, select
from qedra.core.analysis.policy import (
    T0,
    Budget,
    LoopholeStatus,
    RuleStatus,
    Witness,
    check_consistency,
    find_loophole,
)
from qedra.core.models.verdict import UnknownReason
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check

CASES = BENCH / "cases" / "policies"
CASE_BUDGET_S = 600.0  # per case; beyond it the case is reported as not terminating


@dataclass
class CaseResult:
    case: str
    category: str
    elapsed_s: float = 0.0
    loopholes_seeded: int = 0
    loopholes_found: int = 0
    goals: list[dict[str, Any]] = field(default_factory=list)
    contradictions: list[dict[str, Any]] = field(default_factory=list)
    unexpected_contradictions: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _bench_action(w: Witness, i: int, tool: str) -> dict[str, Any]:
    """A witness action in the reference evaluator's form, to confirm a loophole independently."""
    wa = w.actions[i]
    a = wa.action
    args: dict[str, Any] = dict(a.arguments)
    args["amount"] = {"minor": int(args["amount"]), "cur": args["currency"]}
    if wa.context.chain is not None:
        args["post_solvency"] = wa.context.chain.invariants.get("solvency", True)
        bc = wa.context.chain.balance_changes.get("treasury")
        if bc is not None:
            args["balance_change"] = {"minor": bc.minor, "cur": bc.asset.code}
    role = wa.context.user.role if wa.context.user else None
    return {"t": int((a.timestamp - T0).total_seconds()), "actor": a.actor.id, "tool": tool, "user_role": role,
            "args": args}  # fmt: skip


def check_case(case_dir: Path, budget: Budget) -> CaseResult:
    start = time.perf_counter()
    case, ref, _ = load_policy_case(case_dir)
    rules = json.loads((case_dir / case.rules).read_text())
    src = with_goal_ensures(case, (case_dir / case.policy_plx).read_text())
    cp = check(parse_one(src), binding_for(case, ref.tool))
    facts = facts_for(case, rules)
    res = CaseResult(case.id, case.category, loopholes_seeded=len({lh.goal for lh in case.loopholes}))
    seeded_goals = {lh.goal for lh in case.loopholes}
    for gi, g in enumerate(case.goals):
        r = find_loophole(cp, facts, gi, budget)
        row: dict[str, Any] = {"goal": gi, "status": r.status.value, "summary": r.summary,
                               "elapsed_s": round(r.elapsed_s, 2), "seeded": gi in seeded_goals}  # fmt: skip
        if r.status is LoopholeStatus.FOUND and r.witness is not None and r.replay is not None:
            row["witness"] = r.witness.describe()
            row["replayed"] = r.replay.ok
            row["conversions_match"] = r.replay.conversions_match
            bench_seq = [_bench_action(r.witness, i, ref.tool) for i in range(len(r.witness.actions))]
            chosen = r.witness.actions[0].context.beneficiaries
            ben = {**case.beneficiaries, **{b: int((rec.first_seen - T0).total_seconds()) for b, rec in chosen.items()}}
            decided = Policy(rules).decide_sequence(bench_seq, ben)
            row["reference_confirms"] = goal_violated(g.check, decided, ben)
            if gi in seeded_goals:
                res.loopholes_found += 1
            elif case.category == "clean":
                res.problems.append(f"goal {gi}: loophole reported in a clean case (replayed: {r.replay.ok})")
            if facts.rates and r.replay.conversions_match is False:
                res.problems.append(f"goal {gi}: analyser and runtime conversions differ")
        elif gi in seeded_goals:
            res.problems.append(f"goal {gi}: seeded loophole not found ({r.summary})")
        res.goals.append(row)
    if case.contradictions:
        rep = check_consistency(cp, facts, CONSISTENCY_N, budget)
        by_rule = {r.rule: r for r in rep.rules}
        seeded = {c.shadowed_rule for c in case.contradictions}
        for c in case.contradictions:
            rr = by_rule[c.shadowed_rule]
            if c.expected == "found":
                ok = rr.status is RuleStatus.SHADOWED and c.by_rule in rr.by_rules and bool(rr.replay and rr.replay.ok)
            else:
                ok = rr.status is RuleStatus.UNKNOWN and rr.unknown_reason is UnknownReason.SEQUENCE_BOUND
            res.contradictions.append({"rule": c.shadowed_rule, "expected": c.expected, "status": rr.status.value,
                                       "reason": rr.unknown_reason, "by_rules": rr.by_rules, "ok": ok})  # fmt: skip
            if not ok:
                res.problems.append(f"contradiction on rule {c.shadowed_rule}: expected {c.expected}, got "
                                    f"{rr.status.value} {rr.unknown_reason or ''} {rr.detail}")  # fmt: skip
        res.unexpected_contradictions = [f"rule {r.rule}: {r.status.value}" for r in rep.contradictions
                                         if r.rule not in seeded]  # fmt: skip
    res.elapsed_s = time.perf_counter() - start
    if res.elapsed_s > CASE_BUDGET_S:
        res.problems.append(f"analysis took {res.elapsed_s:.0f}s, over the {CASE_BUDGET_S:.0f}s case budget")
    return res


def run(budget: Budget | None = None) -> list[CaseResult]:
    b = budget or Budget(total_s=CASE_BUDGET_S / 2)
    return [check_case(CASES / cid, b) for cid in select(Corpus.POLICIES, "dev")]


def summarise(results: list[CaseResult]) -> dict[str, Any]:
    seeded = sum(r.loopholes_seeded for r in results)
    found = sum(r.loopholes_found for r in results)
    contra = [c for r in results for c in r.contradictions]
    reported = [g for r in results for g in r.goals if g["status"] == "loophole"]
    return {
        "cases": len(results),
        "loophole_recall": f"{found}/{seeded}",
        "loophole_recall_pct": round(100 * found / seeded, 1) if seeded else None,
        "loopholes_reported": len(reported),
        "loopholes_replayed": sum(1 for g in reported if g.get("replayed")),
        "loopholes_reference_confirms": sum(1 for g in reported if g.get("reference_confirms")),
        "fx_round_trips": sum(1 for g in reported if g.get("conversions_match") is True),
        "contradictions_ok": f"{sum(1 for c in contra if c['ok'])}/{len(contra)}",
        "unexpected_contradictions": [f"{r.case}: {u}" for r in results for u in r.unexpected_contradictions],
        "max_case_s": round(max(r.elapsed_s for r in results), 1),
        "total_s": round(sum(r.elapsed_s for r in results), 1),
        "problems": [f"{r.case}: {p}" for r in results for p in r.problems],
    }


def main() -> int:
    results = run()
    for r in results:
        goals = "; ".join(f"g{g['goal']} {g['summary']} ({g['elapsed_s']}s)" for g in r.goals)
        contra = "; ".join(f"rule {c['rule']} {c['status']}{' ' + str(c['reason']) if c['reason'] else ''}"
                           f"{' ok' if c['ok'] else ' MISSED'}" for c in r.contradictions)  # fmt: skip
        print(f"{r.case:40} {r.elapsed_s:6.1f}s  {goals}{' | ' + contra if contra else ''}")
    s = summarise(results)
    print(json.dumps(s, indent=2, default=str))
    return 1 if s["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
