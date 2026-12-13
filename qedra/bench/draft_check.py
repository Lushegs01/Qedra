"""M11 gate: does the policy analysis catch loopholes seeded into drafted policies?

No model drafts are measured here: the owner declined a paid LLM run (M6), so the drafts are *draft-shaped*
policies, not model output. Method, on the dev policy split only:

1. Base drafts: every dev case with goals, in its loophole-free form (``policy.plx`` for clean cases,
   ``policy_fixed.plx`` for loophole cases), with the case's machine goals as ``ensure`` clauses (D-067) - the shape
   ``draft_policy`` asks the model for (rules plus checkable goals).
2. Seeding: mutation operators change one rule line each (never a goal): loosen a money threshold 10x, shrink an
   aggregate window, drop the current call from an aggregate, re-key an aggregate (actor <-> beneficiary), relax a
   comparison at its boundary, delete a deny/require_approval rule. A mutant that no longer parses or type-checks is
   discarded (``draft_policy`` would have sent it back for repair).
3. Ground truth, independent of the analyser: a seeded mutant counts as a loophole only if a random search through
   Guard's *runtime* engine (not the Z3 encoding) finds a sequence, within the goal's action bound, whose allowed
   actions break the goal by the runtime's own goal check. Mutants the search cannot break are reported, not scored.
4. Detection: ``find_loophole`` on each goal of the mutant; detected if it reports a loophole that replays.

Target (spec M11): the analysis catches >= 90% of the seeded (search-confirmed) loopholes.
"""

from __future__ import annotations

import json
import random
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from qedra.bench.plx_bridge import binding_for, facts_for, with_goal_ensures
from qedra.bench.policy_cases import PolicyCase, load_policy_case
from qedra.bench.runtime_check import T0, _to_runtime
from qedra.bench.schema import Corpus
from qedra.bench.split import BENCH, select
from qedra.core.analysis.policy import Budget, LoopholeStatus, find_loophole
from qedra.core.models.verdict import DecisionOutcome
from qedra.core.plx.parser import PlxSyntaxError, parse_one
from qedra.core.plx.types import CheckedPolicy, PlxTypeError, check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.evaluator import CompiledPolicy
from qedra.core.runtime.record import Rec, normalize
from qedra.core.runtime.store import Store, make_engine

CASES = BENCH / "cases" / "policies"
SEARCH_SAMPLES = 1500  # random sequences per goal per mutant
RULE_LINE = re.compile(r"^\s*(deny|require_approval)\b.*$", re.MULTILINE)
MONEY = re.compile(r"(?<![\w.])(\d[\d_]*)(\s+[A-Z]{3,4})\b")
WINDOWS = {"24h": "1h", "7d": "24h", "1h": "1m", "30d": "7d"}
KEYS = [("prev.actor == call.actor", "prev.to == call.to"), ("prev.to == call.to", "prev.actor == call.actor")]
CURRENT = re.compile(r"\s*\+\s*(convert\(call\.amount,\s*[A-Z]+\)|call\.amount)")


@dataclass
class Mutant:
    case: str
    operator: str
    line: int
    source: str


@dataclass
class MutantResult:
    case: str
    operator: str
    line: int
    status: str  # "invalid" | "not_confirmed" | "detected" | "missed"
    goals_broken_by_search: list[int] = field(default_factory=list)
    analyser: list[str] = field(default_factory=list)
    seconds: float = 0.0


def _replace_in_line(src: str, m: re.Match[str], new_line: str) -> str:
    return src[: m.start()] + new_line + src[m.end() :]


def mutants(case_id: str, src: str) -> list[Mutant]:
    """Every single-rule-line mutation of ``src`` (goal lines are never touched)."""
    out: list[Mutant] = []
    for m in RULE_LINE.finditer(src):
        line, no = m.group(0), src[: m.start()].count("\n") + 1

        def add(op: str, new: str, line: str = line, m: re.Match[str] = m, no: int = no) -> None:
            if new != line:
                out.append(Mutant(case_id, op, no, _replace_in_line(src, m, new)))

        mm = MONEY.search(line.split(" when ", 1)[-1])
        if mm:
            head, cond = line.split(" when ", 1)
            num = int(mm.group(1).replace("_", "")) * 10
            add("threshold_x10", head + " when " + cond[: mm.start()] + f"{num:_}" + mm.group(2) + cond[mm.end() :])
        for w, shorter in WINDOWS.items():
            if f"over {w}" in line:
                add(f"window_{w}_to_{shorter}", line.replace(f"over {w}", f"over {shorter}"))
        if ")" in line and CURRENT.search(line.split(")", 1)[1] if ")" in line else ""):
            add("drop_current_call", line[: line.index(")") + 1] + CURRENT.sub("", line[line.index(")") + 1 :], 1))
        for a, b in KEYS:
            if a in line:
                add("rekey_aggregate", line.replace(a, b))
        if " >= " in line:
            add("relax_boundary", line.replace(" >= ", " > ", 1))
        out.append(Mutant(case_id, "delete_rule", no, _replace_in_line(src, m, "")))
    return out


def _search(case: PolicyCase, rules: dict[str, Any], cp: CheckedPolicy, samples: int) -> list[int]:
    """Goals a random runtime search breaks (allowed actions only, judged by the runtime's own goal check)."""
    rng = random.Random(case.id)  # noqa: S311 - deterministic test data, not security
    shapes = [a for ex in case.expectations for a in ex.sequence] + [a for lh in case.loopholes for a in lh.sequence]
    compiled = CompiledPolicy.of(cp)
    broken: list[int] = []
    for gi, goal in enumerate(case.goals):
        for _ in range(samples):
            n = rng.randint(1, goal.within)
            t, seq = 0, []
            for _ in range(n):
                base = rng.choice(shapes)
                t += rng.choice([0, 1, 60, 1800, 3600, 3 * 3600, 6 * 3600, 23 * 3600, 25 * 3600])
                args = dict(base["args"])
                if "amount" in args:
                    m = args["amount"]
                    scale = rng.choice([1, 1, 2, 3, 5, 10, 20]) / rng.choice([1, 2, 4, 10])
                    args["amount"] = {"minor": max(1, int(m["minor"] * scale)), "cur": m["cur"]}
                if rng.random() < 0.3 and "to" in args:
                    args["to"] = rng.choice([s["args"].get("to", args["to"]) for s in shapes])
                actor = base["actor"] if rng.random() < 0.7 else rng.choice([s["actor"] for s in shapes])
                seq.append({**base, "actor": actor, "t": t, "args": args})
            if _breaks(case, rules, cp, compiled, gi=gi, seq=seq):
                broken.append(gi)
                break
    return broken


def _breaks(case: PolicyCase, rules: dict[str, Any], cp: CheckedPolicy, compiled: CompiledPolicy, *, gi: int,
            seq: list[dict[str, Any]]) -> bool:  # fmt: skip
    e = GuardEngine(Store(make_engine()))
    e.activate(cp, T0 - timedelta(days=1))
    executed: list[Rec] = []
    for i, a in enumerate(seq):
        action, ctx = _to_runtime(a, i, rules, case.beneficiaries)
        d = e.decide(action, ctx).decision
        if d.outcome is not DecisionOutcome.ALLOW:
            continue
        rec = normalize(action, cp.binding, ctx.now)
        rec = Rec(rec.id, rec.t_us, rec.actor, rec.tool, rec.fields, compiled.conversions_for(rec, ctx), rec.tx)
        if compiled.goal_holds(gi, rec, executed, ctx) is False:
            return True
        executed.append(rec)
    return False


def base_draft(case_dir: Path) -> tuple[PolicyCase, dict[str, Any], str] | None:
    case, _, _ = load_policy_case(case_dir)
    if not case.goals or case.category == "contradiction":
        return None
    plx = "policy_fixed.plx" if case.fixed_rules else case.policy_plx
    rules = json.loads((case_dir / (case.fixed_rules or case.rules)).read_text())
    return case, rules, with_goal_ensures(case, (case_dir / plx).read_text())


def run(samples: int = SEARCH_SAMPLES) -> dict[str, Any]:
    results: list[MutantResult] = []
    base_findings: list[str] = []
    for cid in select(Corpus.POLICIES, "dev"):
        loaded = base_draft(CASES / cid)
        if loaded is None:
            continue
        case, rules, src = loaded
        binding = binding_for(case, rules["tool"])
        facts = facts_for(case, rules)
        base_cp = check(parse_one(src), binding)
        for gi in range(len(case.goals)):  # the unmutated draft must be clean, or every mutant would look "caught"
            base_r = find_loophole(base_cp, facts, gi, Budget())
            if base_r.status is LoopholeStatus.FOUND:
                base_findings.append(f"{cid} goal {gi}: loophole in the unmutated draft")
        if _search(case, rules, base_cp, samples):
            base_findings.append(f"{cid}: random search breaks the unmutated draft")
        for mu in mutants(cid, src):
            t0 = time.perf_counter()
            res = MutantResult(cid, mu.operator, mu.line, "invalid")
            try:
                cp = check(parse_one(mu.source), binding)
            except (PlxSyntaxError, PlxTypeError):
                results.append(res)
                continue
            res.goals_broken_by_search = _search(case, rules, cp, samples)
            found = []
            for gi in range(len(case.goals)):
                g = find_loophole(cp, facts, gi, Budget())
                res.analyser.append(f"goal {gi}: {g.status.value}")
                if g.status is LoopholeStatus.FOUND and g.replay is not None and g.replay.ok:
                    found.append(gi)
            if not res.goals_broken_by_search:
                res.status = "not_confirmed" + ("_but_analyser_found" if found else "")
            else:
                res.status = "detected" if found else "missed"
            res.seconds = round(time.perf_counter() - t0, 2)
            results.append(res)
    scored = [r for r in results if r.status in {"detected", "missed"}]
    detected = sum(r.status == "detected" for r in scored)
    by_op: dict[str, dict[str, int]] = {}
    for r in results:
        by_op.setdefault(r.operator, {}).setdefault(r.status, 0)
        by_op[r.operator][r.status] += 1
    return {
        "mutants": len(results),
        "invalid": sum(r.status == "invalid" for r in results),
        "seeded_confirmed": len(scored),
        "detected": detected,
        "missed": [f"{r.case} line {r.line} {r.operator}: {r.analyser}" for r in scored if r.status == "missed"],
        "not_confirmed": sum(r.status.startswith("not_confirmed") for r in results),
        "not_confirmed_but_analyser_found": sum(r.status == "not_confirmed_but_analyser_found" for r in results),
        "detection_rate": round(detected / len(scored), 4) if scored else None,
        "base_findings": base_findings,
        "by_operator": by_op,
        "search_samples": samples,
    }


def main() -> int:
    t0 = time.perf_counter()
    out = run()
    out["seconds"] = round(time.perf_counter() - t0, 1)
    print(json.dumps(out, indent=2))
    ok = out["detection_rate"] is not None and out["detection_rate"] >= 0.9 and not out["base_findings"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
