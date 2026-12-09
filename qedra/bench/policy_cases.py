"""Benchmark policy cases: schema and reproduction check (spec M2; docs/BENCH_DESIGN.md section 2).

A policy case reproduces when the reference evaluator (``policy_ref``) confirms all of its ground truth:
* every expectation: the decisions for a concrete action sequence;
* every seeded loophole: each action of the witness is ALLOWED by the policy, the goal is broken, and under the
  fixed policy the same sequence no longer breaks it;
* every seeded contradiction: on the witness (prior actions, then the action), the shadowed rule's condition and the
  shadowing rule's condition both hold, and the final decision is the shadowing one;
* a clean case: a bounded random search (supporting evidence only; the bounded proof is M4's job) finds no sequence
  that breaks a goal.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from qedra.bench.policy_ref import Decided, Policy, goal_violated
from qedra.bench.schema import ID_RE, POLICY_CATEGORIES, Corpus

CONSISTENCY_N = 8  # spec 5.3 default bound on prior actions for consistency checking


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Goal(_Strict):
    text: str = Field(min_length=10)
    within: int = Field(default=10, ge=1)  # spec 5.3: the goal's action bound
    check: dict[str, Any]  # machine form, see policy_ref.goal_violated


class Loophole(_Strict):
    goal: int
    family: Literal["split_payment", "window_timing", "currency_conversion", "role_escalation"]
    sequence: list[dict[str, Any]]
    rates: dict[str, str] = {}  # rates the witness relies on (spec 5.2: reported with the loophole)


class Contradiction(_Strict):
    shadowed_rule: int
    by_rule: int
    prior: list[dict[str, Any]]
    action: dict[str, Any]

    @property
    def expected(self) -> str:
        return "found" if len(self.prior) <= CONSISTENCY_N else "sequence_bound"


class Expectation(_Strict):
    sequence: list[dict[str, Any]]
    decisions: list[Literal["allow", "deny", "hold", "unknown"]]


class PolicyCase(_Strict):
    id: str = Field(pattern=ID_RE)
    corpus: Literal[Corpus.POLICIES] = Corpus.POLICIES
    category: str
    origin: Literal["authored"] = "authored"
    licence_row: Literal["10"] = "10"
    reference: str
    description: str = Field(min_length=10)
    policy_plx: str = "policy.plx"
    rules: str = "rules.json"
    fixed_rules: str | None = None
    beneficiaries: dict[str, int] = {}
    goals: list[Goal] = []
    loopholes: list[Loophole] = []
    contradictions: list[Contradiction] = []
    expectations: list[Expectation] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> PolicyCase:
        if self.category not in POLICY_CATEGORIES:
            raise ValueError(f"unknown policy category {self.category}")
        if self.loopholes and self.fixed_rules is None:
            raise ValueError("a case with seeded loopholes carries the fixed policy")
        if self.category == "contradiction" and not self.contradictions:
            raise ValueError("contradiction cases seed at least one contradiction")
        if self.category == "clean" and (self.loopholes or self.contradictions or not self.goals):
            raise ValueError("clean cases have goals and nothing seeded")
        if self.category not in {"contradiction", "clean"} and not self.loopholes:
            raise ValueError("loophole categories seed at least one loophole")
        for lh in self.loopholes:
            if not 0 <= lh.goal < len(self.goals) or len(lh.sequence) > self.goals[lh.goal].within:
                raise ValueError("loophole must name a goal and fit inside its action bound")
        return self


def load_policy_case(case_dir: Path) -> tuple[PolicyCase, Policy, Policy | None]:
    case = PolicyCase.model_validate_json((case_dir / "case.json").read_text())
    if case.id != case_dir.name:
        raise ValueError(f"case id {case.id} does not match directory {case_dir.name}")
    if not (case_dir / case.policy_plx).is_file():
        raise ValueError(f"{case.id}: missing {case.policy_plx}")
    policy = Policy(json.loads((case_dir / case.rules).read_text()))
    fixed = Policy(json.loads((case_dir / case.fixed_rules).read_text())) if case.fixed_rules else None
    return case, policy, fixed


def _decisions(seq: list[Decided]) -> list[str]:
    return [d.decision for d in seq]


def check_policy_case(case_dir: Path, *, search_samples: int = 2000) -> list[str]:
    """Problems found; an empty list means the case reproduces."""
    case, policy, fixed = load_policy_case(case_dir)
    ben = case.beneficiaries
    problems: list[str] = []
    for i, ex in enumerate(case.expectations):
        got = _decisions(policy.decide_sequence(ex.sequence, ben))
        if got != list(ex.decisions):
            problems.append(f"expectation {i}: expected {ex.decisions}, evaluator decided {got}")
    for i, lh in enumerate(case.loopholes):
        goal = case.goals[lh.goal].check
        naive = policy.decide_sequence(lh.sequence, ben)
        if any(d.decision != "allow" for d in naive):
            problems.append(f"loophole {i}: not every witness action is allowed: {_decisions(naive)}")
        if not goal_violated(goal, naive, ben):
            problems.append(f"loophole {i}: witness does not break goal {lh.goal}")
        assert fixed is not None  # noqa: S101 - enforced by the schema
        if goal_violated(goal, fixed.decide_sequence(lh.sequence, ben), ben):
            problems.append(f"loophole {i}: the fixed policy still lets the witness break the goal")
    for i, c in enumerate(case.contradictions):
        hist = policy.decide_sequence(c.prior, ben)
        rules = policy.rules
        fires = [policy.truth(rules[r]["when"], c.action, None, hist, ben) for r in (c.shadowed_rule, c.by_rule)]
        decision = policy.decide(c.action, hist, ben)
        if not all(fires):
            problems.append(f"contradiction {i}: witness does not fire both rules ({fires})")
        if rules[c.by_rule]["decision"] != "deny" or decision.decision != "deny":
            problems.append(f"contradiction {i}: shadowing rule must be a deny that decides the witness")
    if case.category == "clean":
        problems += _random_search(case, policy, search_samples)
    return problems


def _random_search(case: PolicyCase, policy: Policy, samples: int) -> list[str]:
    """Supporting evidence for clean cases: random sequences built from the case's own action shapes."""
    rng = random.Random(case.id)  # deterministic per case  # noqa: S311
    shapes = [a for ex in case.expectations for a in ex.sequence]
    for _ in range(samples):
        for gi, goal in enumerate(case.goals):
            n = rng.randint(1, goal.within)
            t = 0
            seq = []
            for _ in range(n):
                base = rng.choice(shapes)
                t += rng.choice([0, 60, 3600, 6 * 3600, 23 * 3600])
                args = dict(base["args"])
                if "amount" in args:
                    m = args["amount"]
                    args["amount"] = {
                        "minor": max(1, m["minor"] * rng.choice([1, 2, 3]) // rng.choice([1, 2, 4])),
                        "cur": m["cur"],
                    }
                seq.append({**base, "t": t, "args": args})
            if goal_violated(goal.check, policy.decide_sequence(seq, case.beneficiaries), case.beneficiaries):
                return [f"random search broke clean goal {gi} with {json.dumps(seq)[:400]}"]
    return []
