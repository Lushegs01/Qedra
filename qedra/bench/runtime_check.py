"""Cross-check the M3 runtime (parser, type checker, decision engine) against the M2 reference evaluator.

For every dev-split policy case, each concrete action sequence the case carries (expectations, loophole witnesses,
contradiction witnesses) is decided twice: by ``qedra.bench.policy_ref`` (an independent, deliberately simple
implementation of spec 5.2 that M2 confirmed the case's ground truth with) and by the product ``GuardEngine`` running
the case's own ``policy.plx``. Every per-action outcome must agree, after one documented mapping:

* reference ``unknown`` is runtime ``HOLD`` (spec 5.4: an unknown is held, fail closed);
* reference ``hold`` where **no allow rule fired** is runtime ``DENY default_deny`` (D-060: an approval can only
  release an action some allow rule admits). Such rows are reported as ``expected_divergence``, never silently merged.

Held-out cases are never opened here (bias control, docs/BENCH_DESIGN.md): only ``split.select(..., "dev")``.

Run: ``python -m qedra.bench.runtime_check``.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

from qedra.bench.plx_bridge import binding_for
from qedra.bench.policy_cases import PolicyCase, load_policy_case
from qedra.bench.policy_ref import Policy
from qedra.bench.schema import Corpus
from qedra.bench.split import BENCH, select
from qedra.core.models.action import Action, ActionKind, Actor, ActorKind, ChainTxTarget, ToolTarget
from qedra.core.models.context import BeneficiaryRecord, ChainFacts, Context, UserFacts
from qedra.core.models.money import Money, Rate, asset
from qedra.core.models.verdict import DecisionOutcome, SystemReason
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine

__all__ = ["Report", "Row", "check_case", "main", "parse_one", "run"]

T0 = datetime(2026, 1, 1, tzinfo=UTC)
CASES = BENCH / "cases" / "policies"
REF_TO_RUNTIME = {"allow": "ALLOW", "deny": "DENY", "hold": "HOLD", "unknown": "HOLD"}


@dataclass
class Row:
    case: str
    sequence: str
    index: int
    reference: str
    runtime: str
    detail: str


@dataclass
class Report:
    cases: int = 0
    actions: int = 0
    agree: int = 0
    expected_divergence: list[Row] = field(default_factory=list)
    mismatches: list[Row] = field(default_factory=list)


def _sequences(case: PolicyCase) -> list[tuple[str, list[dict[str, Any]]]]:
    out = [(f"expectation {i}", list(e.sequence)) for i, e in enumerate(case.expectations)]
    out += [(f"loophole {i}", list(lh.sequence)) for i, lh in enumerate(case.loopholes)]
    out += [(f"contradiction {i}", [*c.prior, c.action]) for i, c in enumerate(case.contradictions)]
    return out


def _rates(rules: dict[str, Any], t: int) -> tuple[Rate, ...]:
    """The reference rate schedule as the runtime sees it at time ``t``: the latest point at or before ``t``."""
    out = []
    for pair, spec in rules.get("rates", {}).items():
        src, dst = pair.split("->")
        pts = [p for p in spec["points"] if int(p["t"]) <= t]
        if not pts:
            continue
        p = max(pts, key=lambda q: int(q["t"]))
        dur = spec["max_age"]
        unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[dur[-1]]
        out.append(
            Rate(
                base=asset(src),
                quote=asset(dst),
                value=Fraction(p["rate"]),
                as_of=T0 + timedelta(seconds=int(p["t"])),
                max_age=timedelta(seconds=int(dur[:-1]) * unit),
            )
        )
    return tuple(out)


def _to_runtime(a: dict[str, Any], i: int, rules: dict[str, Any], ben: dict[str, int]) -> tuple[Action, Context]:
    args = dict(a["args"])
    chain = None
    if a["tool"].startswith("chain:"):
        solvent = args.pop("post_solvency", None)
        bc = args.pop("balance_change", None)
        chain = ChainFacts(
            invariants={} if solvent is None else {"solvency": bool(solvent)},
            balance_changes={} if bc is None else {"treasury": Money(minor=int(bc["minor"]), asset=asset(bc["cur"]))},
        )
        target: ChainTxTarget | ToolTarget = ChainTxTarget.model_validate(
            {"chain_id": 1, "to": args.get("to"), "from": a["actor"], "nonce": i, "value_wei": 0}
        )
        kind = ActionKind.CHAIN_TX
    else:
        target, kind = ToolTarget(tool=a["tool"]), ActionKind.TOOL_CALL
    args["amount"] = int(args["amount"]["minor"])  # MINOR amount format; the currency travels in `currency`
    when = T0 + timedelta(seconds=int(a["t"]))
    action = Action(
        id=f"x{i}",
        kind=kind,
        tenant="bench",
        actor=Actor(id=a["actor"], kind=ActorKind.AGENT),
        target=target,
        arguments=args,
        timestamp=when,
    )
    role = a.get("user_role")
    ctx = Context(
        now=when,
        beneficiaries={
            k: BeneficiaryRecord(id=k, first_seen=T0 + timedelta(seconds=v), verification_tier=1, country="NG")
            for k, v in ben.items()
        },
        user=UserFacts(id=f"user-{role}", role=role, roles=frozenset({role} if role else ())),
        rates=_rates(rules, int(a["t"])),
        allowlists={k: frozenset(v) for k, v in rules.get("allowlists", {}).items()},
        chain=chain,
    )
    return action, ctx


def _allow_fired(ref: Policy, a: dict[str, Any], hist: list[Any], ben: dict[str, int]) -> bool:
    for r in ref.rules:
        if r["decision"] != "allow":
            continue
        try:
            if ref.truth(r["when"], a, None, hist, ben):
                return True
        except Exception:  # noqa: S112 - an unknown allow did not fire
            continue
    return False


def check_case(case_dir: Path, report: Report) -> None:
    case, ref, _ = load_policy_case(case_dir)
    rules = json.loads((case_dir / case.rules).read_text())
    src = (case_dir / case.policy_plx).read_text()
    plx = parse_one(src)
    tool = ref.tool
    cp = check(plx, binding_for(case, tool))
    report.cases += 1
    for label, seq in _sequences(case):
        e = GuardEngine(Store(make_engine()))
        e.activate(cp, T0)
        hist = ref.decide_sequence(seq, case.beneficiaries)
        for i, (a, rd) in enumerate(zip(seq, hist, strict=True)):
            action, ctx = _to_runtime(a, i, rules, case.beneficiaries)
            got = e.decide(action, ctx).decision
            want = REF_TO_RUNTIME[rd.decision]
            report.actions += 1
            row = Row(case.id, label, i, rd.decision, got.outcome.value, got.reason or str(got.system_reason))
            if got.outcome.value == want:
                report.agree += 1
            elif (
                rd.decision == "hold"
                and got.outcome is DecisionOutcome.DENY
                and got.system_reason is SystemReason.DEFAULT_DENY
                and not _allow_fired(ref, a, hist[:i], case.beneficiaries)
            ):
                report.expected_divergence.append(row)
            else:
                report.mismatches.append(row)


def run() -> Report:
    report = Report()
    for cid in select(Corpus.POLICIES, "dev"):
        check_case(CASES / cid, report)
    return report


def main() -> int:
    r = run()
    print(f"dev policy cases: {r.cases}, actions decided: {r.actions}, agree: {r.agree}")
    print(f"expected divergences (D-060, approval fired but no allow): {len(r.expected_divergence)}")
    for row in r.expected_divergence:
        print(f"  {row.case} {row.sequence} #{row.index}: reference {row.reference}, runtime {row.runtime}")
    print(f"mismatches: {len(r.mismatches)}")
    for row in r.mismatches:
        print(
            f"  {row.case} {row.sequence} #{row.index}: reference {row.reference}, runtime {row.runtime} ({row.detail})"
        )
    return 1 if r.mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
