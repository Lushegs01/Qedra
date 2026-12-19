"""Static policy analysis (spec 5.3): consistency, loopholes, dead and redundant rules, coverage gaps, diffs.

Every finding with a witness is decoded into concrete actions and replayed through the product runtime
(``GuardEngine``) before it is reported (rule 3): the runtime must take exactly the decisions the solver predicted,
and for a loophole the goal must break on the executed actions, checked by the runtime's own evaluator. A witness
that does not replay is reported as UNKNOWN(``not_reproduced``), never as a finding. "Nothing found" is always
stated with its bound ("no loophole within k actions", "consistent within N prior actions"), never as "safe".
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from fractions import Fraction
from typing import Any

import z3

from qedra.core.analysis.encode import AnalysisFacts, Encoding, EncodingError, RateMode
from qedra.core.analysis.smt import DEFAULT_RLIMIT, DEFAULT_TIMEOUT_MS, SmtResult, SmtStatus
from qedra.core.models.action import Action, ActionKind, Actor, ActorKind, ChainTxTarget, ToolTarget
from qedra.core.models.context import BeneficiaryRecord, ChainFacts, Context, UserFacts
from qedra.core.models.money import Money, Rate, asset
from qedra.core.models.verdict import DecisionOutcome, UnknownReason
from qedra.core.plx.ast import MoneyLit, RuleKind, StrLit, TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind
from qedra.core.plx.types import CheckedPolicy
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.evaluator import CompiledPolicy
from qedra.core.runtime.record import Rec, normalize
from qedra.core.runtime.store import Store, make_engine

DEFAULT_CONSISTENCY_N = 8  # spec 5.3
T0 = datetime(2026, 1, 1, tzinfo=UTC)  # the analysis clock's zero, for replay
_CHAIN_IDS = {"ethereum": 1, "optimism": 10, "polygon": 137, "base": 8453, "arbitrum": 42161, "sepolia": 11155111}
_DECISIONS = {0: DecisionOutcome.ALLOW, 1: DecisionOutcome.HOLD, 2: DecisionOutcome.DENY}


@dataclass(frozen=True)
class Budget:
    rlimit: int = DEFAULT_RLIMIT
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    total_s: float = 300.0  # per analysis (one goal, one rule): beyond it the result is UNKNOWN(timeout)


# ---- witnesses ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class WitnessAction:
    action: Action
    context: Context
    expected: DecisionOutcome
    conversions: Mapping[tuple[str, str], int]  # (field, target) -> minor units, as the analyser computed them


@dataclass(frozen=True)
class Witness:
    actions: tuple[WitnessAction, ...]
    rate_mode: RateMode

    def describe(self) -> list[str]:
        out = []
        for i, w in enumerate(self.actions):
            a = w.action
            t = int((a.timestamp - T0).total_seconds())
            role = w.context.user.role if w.context.user else None
            out.append(f"#{i} t={t}s actor={a.actor.id} role={role} args={dict(a.arguments)} -> {w.expected.value}")
        return out


@dataclass(frozen=True)
class Replay:
    ok: bool
    decisions: tuple[DecisionOutcome, ...]
    detail: str = ""
    conversions_match: bool | None = None  # None: the witness involved no conversion


def _decode_args(enc: Encoding, m: Mapping[str, Any], i: int, b: Binding) -> dict[str, Any]:
    present = enc.acts[i].present
    args: dict[str, Any] = {}
    absent = {n for n in b.fields if n in present and not m[f"has_{n}_{i}"]}
    for name, spec in sorted(b.fields.items()):
        if name in absent:
            continue
        raw = m[f"f_{name}_{i}"]
        if spec.kind is FieldKind.STR:
            args[name] = enc.decode_str(int(raw), name)
        elif spec.kind is FieldKind.BOOL:
            args[name] = bool(raw)
        elif spec.kind is FieldKind.INT:
            args[name] = int(raw)
        elif spec.kind is FieldKind.JSON:
            args[name] = {}  # rules can never read it, so any value is a valid witness
    for name, spec in sorted(b.fields.items()):  # money last: its currency may be another field
        if spec.kind is not FieldKind.MONEY or name in absent:
            continue
        minor = int(m[f"f_{name}_{i}"])
        cur = str(args[spec.currency_field]) if spec.currency_field else next(iter(spec.assets))
        args[name] = (
            minor if spec.amount_format is AmountFormat.MINOR else str(Money(minor=minor, asset=asset(cur))).split()[0]
        )
    return args


def _decode_rates(enc: Encoding, m: Mapping[str, Any], i: int, when: datetime) -> tuple[Rate, ...]:
    out = []
    for base, quote in sorted(enc.facts.rates):
        val = enc.acts[i].rates[(base, quote)]
        r = val if isinstance(val, Fraction) else Fraction(m[f"rate_{base}_{quote}_{i}"])
        out.append(Rate(base=asset(base), quote=asset(quote), value=r, as_of=when, max_age=timedelta(days=3650)))
    return tuple(out)


def _decode_target(
    enc: Encoding, m: Mapping[str, Any], i: int, b: Binding
) -> tuple[ChainTxTarget | ToolTarget, ActionKind, ChainFacts | None]:
    if b.target_kind is not TargetKind.CHAIN:
        return ToolTarget(tool=b.target), ActionKind.TOOL_CALL, None
    a = enc.acts[i]
    chain = ChainFacts(
        invariants={n: bool(m[f"inv_{n}_{i}"]) for n in a.invariants},
        balance_changes={
            acct: Money(minor=int(m[f"bal_{acct}_{i}"]), asset=asset(b.accounts[acct])) for acct in a.balances
        },
    )
    target = ChainTxTarget.model_validate(
        {
            "chain_id": _CHAIN_IDS.get(b.target, 1),
            "to": enc.decode_str(int(m[f"tx_to_{i}"]), "0xaddr"),
            "from": enc.decode_str(int(m[f"tx_from_{i}"]), "0xfrom"),
            "nonce": i,
            "value_wei": int(m[f"tx_value_{i}"]),
        }
    )
    return target, ActionKind.CHAIN_TX, chain


def _decode_user(enc: Encoding, m: Mapping[str, Any], i: int) -> UserFacts:
    role = enc.decode_str(int(m[f"role_{i}"]), "role")
    return UserFacts(
        id=enc.decode_str(int(m[f"user_{i}"]), "user"), role=role, roles=frozenset({role}), kyc_tier=int(m[f"kyc_{i}"])
    )


def _decode_beneficiaries(
    enc: Encoding, m: Mapping[str, Any], args_by_action: Sequence[Mapping[str, Any]]
) -> dict[str, BeneficiaryRecord]:
    """The registry: the configured one, or (when the analysis left it symbolic) the one the solver chose."""
    if enc.facts.beneficiaries is not None:
        return {
            k: BeneficiaryRecord(id=k, first_seen=T0 + timedelta(seconds=v), verification_tier=0, country="NG")
            for k, v in enc.facts.beneficiaries.items()
        }
    out: dict[str, BeneficiaryRecord] = {}
    key = enc.ben_key
    for i, args in enumerate(args_by_action):
        if key not in args or not int(m[f"ben_reg_{i}"]):
            continue
        out[str(args[key])] = BeneficiaryRecord(
            id=str(args[key]),
            first_seen=T0 + timedelta(seconds=int(m[f"ben_first_{i}"])),
            verification_tier=int(m[f"ben_tier_{i}"]),
            country=_country(enc.decode_str(int(m[f"ben_country_{i}"]), "XX")),
        )
    return out


def _decode(
    enc: Encoding, m: Mapping[str, Any], cp: CheckedPolicy, rate_mode: RateMode, policy_index: int = 0
) -> Witness:
    b = cp.binding
    all_args = [_decode_args(enc, m, i, b) for i in range(len(enc.acts))]
    ben = _decode_beneficiaries(enc, m, all_args)
    out = []
    for i, args in enumerate(all_args):
        when = T0 + timedelta(seconds=int(m[f"t_{i}"]))
        target, kind, chain = _decode_target(enc, m, i, b)
        actor = Actor(id=enc.decode_str(int(m[f"actor_{i}"]), "agent"), kind=ActorKind.AGENT)
        action = Action(id=f"w{i}", kind=kind, tenant="analysis", actor=actor, target=target, arguments=args,
                        timestamp=when)  # fmt: skip
        ctx = Context(now=when, beneficiaries=ben, user=_decode_user(enc, m, i), rates=_decode_rates(enc, m, i, when),
                      allowlists=dict(enc.facts.allowlists), chain=chain)  # fmt: skip
        conv = {
            (f, tgt): int(m[f"conv_{i}_{f}_{tgt}"])
            for (f, tgt) in enc.acts[i].conv
            if not m.get(f"conv_unk_{i}_{f}_{tgt}", 1) and f"conv_{i}_{f}_{tgt}" in m
        }
        out.append(WitnessAction(action, ctx, _DECISIONS[int(m[f"decision_{policy_index}_{i}"])], conv))
    return Witness(tuple(out), rate_mode)


def _country(s: str) -> str:
    return s if len(s) == 2 and s.isalpha() and s.isupper() else "NG"


def replay(cp: CheckedPolicy, w: Witness, goal_index: int | None = None) -> Replay:
    """Run the witness through a fresh runtime engine. For a goal, also check it breaks on the executed actions."""
    e = GuardEngine(Store(make_engine()))
    e.activate(cp, T0 - timedelta(days=3650))
    compiled = CompiledPolicy.of(cp)
    got: list[DecisionOutcome] = []
    executed: list[Rec] = []
    broke = False
    conv_ok: bool | None = None
    for wa in w.actions:
        d = e.decide(wa.action, wa.context).decision
        got.append(d.outcome)
        rec = normalize(wa.action, cp.binding, wa.context.now)
        rec = Rec(rec.id, rec.t_us, rec.actor, rec.tool, rec.fields, compiled.conversions_for(rec, wa.context), rec.tx)
        for (fld, tgt), minor in wa.conversions.items():
            runtime = rec.conv.get(fld, {}).get(tgt)
            same_cur = getattr(rec.fields.get(fld), "cur", None) == tgt
            if runtime is None and not same_cur:
                conv_ok = False
            elif runtime is not None:
                conv_ok = (conv_ok is not False) and runtime.minor == minor
        if d.outcome is DecisionOutcome.ALLOW:
            if goal_index is not None and compiled.goal_holds(goal_index, rec, executed, wa.context) is False:
                broke = True
            executed.append(rec)
    expected = tuple(wa.expected for wa in w.actions)
    if tuple(got) != expected:
        return Replay(False, tuple(got), f"runtime decided {[g.value for g in got]}, analysis predicted "
                                         f"{[x.value for x in expected]}", conv_ok)  # fmt: skip
    if goal_index is not None and not broke:
        return Replay(False, tuple(got), "the executed actions do not break the goal in the runtime", conv_ok)
    if conv_ok is False:
        return Replay(False, tuple(got), "analyser and runtime conversions differ", conv_ok)
    return Replay(True, tuple(got), "", conv_ok)


# ---- solving helpers ----------------------------------------------------------------------------------------------


def _solve(enc: Encoding, budget: Budget) -> SmtResult:
    return enc.q.solve(rlimit=budget.rlimit, timeout_ms=budget.timeout_ms)


def _rate_modes(cp: CheckedPolicy, facts: AnalysisFacts) -> list[RateMode]:
    ranged = any(not s.fixed for s in facts.rates.values())
    return [RateMode.CURRENT, RateMode.LOW, RateMode.HIGH] if ranged and cp.convert_targets else [RateMode.CURRENT]


def _needs_symbolic(cp: CheckedPolicy, facts: AnalysisFacts) -> bool:
    return bool(cp.convert_targets) and any(not s.fixed for s in facts.rates.values())


# ---- loopholes ----------------------------------------------------------------------------------------------------


class LoopholeStatus(StrEnum):
    FOUND = "loophole"  # a sequence every rule lets through breaks the goal; replayed through the runtime
    NONE_WITHIN = "no_loophole_within_bound"  # never "safe": only "no loophole within <k> actions"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class GoalResult:
    goal: int
    text: str
    within: int
    status: LoopholeStatus
    witness: Witness | None = None
    replay: Replay | None = None
    unknown_reason: UnknownReason | None = None
    detail: str = ""
    elapsed_s: float = 0.0
    assumptions: tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        if self.status is LoopholeStatus.NONE_WITHIN:
            return f"no loophole within {self.within} actions"
        if self.status is LoopholeStatus.FOUND:
            assert self.witness is not None  # noqa: S101
            return f"loophole: {len(self.witness.actions)} action(s) break the goal"
        return f"unknown ({self.unknown_reason}): {self.detail}"


@dataclass
class _LoopholeSearch:
    cp: CheckedPolicy
    facts: AnalysisFacts
    goal: int
    budget: Budget
    proto: GoalResult
    start: float = field(default_factory=time.perf_counter)
    unknown: tuple[UnknownReason, str] | None = None
    assumptions: tuple[str, ...] = ()

    def done(self, **changes: Any) -> GoalResult:
        return replace(self.proto, elapsed_s=time.perf_counter() - self.start, assumptions=self.assumptions, **changes)

    def confirm(self, enc: Encoding, model: Mapping[str, Any], mode: RateMode) -> GoalResult:
        w = _decode(enc, model, self.cp, mode)
        rp = replay(self.cp, w, self.goal)
        if rp.ok:
            return self.done(status=LoopholeStatus.FOUND, witness=w, replay=rp)
        return self.done(witness=w, replay=rp, unknown_reason=UnknownReason.NOT_REPRODUCED, detail=rp.detail)

    def attempt(self, k: int, mode: RateMode) -> GoalResult | SmtStatus:
        """One query: k actions under ``mode``. Returns a final result, or the solver status to continue on."""
        if time.perf_counter() - self.start > self.budget.total_s:
            return self.done(unknown_reason=UnknownReason.TIMEOUT,
                             detail=f"analysis budget of {self.budget.total_s:.0f}s spent at {k} actions")  # fmt: skip
        try:
            enc = Encoding(self.cp, self.facts, k, rate_mode=mode)
            if mode is RateMode.SYMBOLIC:
                enc.q.add(enc.any_goal_violation(self.goal))
            else:
                enc.q.add(enc.goal_violated_at(self.goal, k - 1))
        except EncodingError as e:
            return self.done(unknown_reason=UnknownReason.UNSUPPORTED_FEATURE, detail=str(e))
        self.assumptions = tuple(enc.assumptions)
        r = _solve(enc, self.budget)
        if r.status is SmtStatus.SAT:
            return self.confirm(enc, r.model, mode)
        if r.status is SmtStatus.UNKNOWN and (self.unknown is None or mode is RateMode.SYMBOLIC):
            self.unknown = (
                r.unknown_reason or UnknownReason.INTERNAL_ERROR,
                f"{k} actions, rates {mode.value}: {r.detail}",
            )
        return r.status

    def run(self, k_max: int) -> GoalResult:
        for mode in _rate_modes(self.cp, self.facts):
            for k in range(1, k_max + 1):
                res = self.attempt(k, mode)
                if isinstance(res, GoalResult):
                    return res
        if _needs_symbolic(self.cp, self.facts):  # linear rate choices found nothing: search every rate path
            linear_unknown = self.unknown
            res = self.attempt(k_max, RateMode.SYMBOLIC)
            if isinstance(res, GoalResult):
                return res
            if res is SmtStatus.UNSAT and linear_unknown is None:
                return self.done(status=LoopholeStatus.NONE_WITHIN)
        if self.unknown is not None:
            return self.done(unknown_reason=self.unknown[0], detail=self.unknown[1])
        return self.done(status=LoopholeStatus.NONE_WITHIN)


def find_loophole(
    cp: CheckedPolicy, facts: AnalysisFacts, goal_index: int, budget: Budget = Budget(), within: int | None = None
) -> GoalResult:
    """Search sequences of 1..k actions (k = the goal's bound) for one that breaks the goal.

    A shortest loophole breaks the goal at its last action (a shorter prefix would otherwise be a loophole), so each
    length is one query with the violation pinned to the last action; UNSAT at every length up to k means no
    sequence of at most k actions breaks the goal (a violation persists in every extension).
    """
    g = cp.policy.goals[goal_index]
    k_max = within if within is not None else g.within
    proto = GoalResult(goal=goal_index, text=g.text, within=k_max, status=LoopholeStatus.UNKNOWN)
    if g.ensure is None:
        return replace(proto, unknown_reason=UnknownReason.UNSUPPORTED_FEATURE,
                       detail="the goal has no ensure clause (prose only)")  # fmt: skip
    return _LoopholeSearch(cp, facts, goal_index, budget, proto).run(k_max)


# ---- consistency: dead, shadowed and redundant rules ----------------------------------------------------------------


class RuleStatus(StrEnum):
    LIVE = "live"  # the rule takes effect on some input within the bound
    SHADOWED = "shadowed"  # contradiction: it fires, but a deny always overrides it (within the bound)
    REDUNDANT = "redundant"  # whenever it fires another rule of the same kind fires too (within the bound)
    UNSATISFIABLE = "unsatisfiable"  # contradiction: its condition can never hold, at any sequence length
    UNKNOWN = "unknown"  # incl. sequence_bound: firing needs more prior actions than the bound


@dataclass(frozen=True)
class RuleResult:
    rule: int
    kind: RuleKind
    text: str
    status: RuleStatus
    by_rules: tuple[int, ...] = ()
    witness: Witness | None = None
    replay: Replay | None = None
    prior_actions: int | None = None
    unknown_reason: UnknownReason | None = None
    detail: str = ""
    bound: int = DEFAULT_CONSISTENCY_N

    @property
    def is_contradiction(self) -> bool:
        return self.status in (RuleStatus.SHADOWED, RuleStatus.UNSATISFIABLE)


Cond = Callable[[Encoding], z3.BoolRef]


def _query(cp: CheckedPolicy, facts: AnalysisFacts, n: int, cond: Cond, budget: Budget, *,
           relax: bool = False) -> tuple[SmtResult, Encoding]:  # fmt: skip
    enc = Encoding(cp, facts, n + 1, relax_aggregates=relax)
    enc.q.add(cond(enc))
    return _solve(enc, budget), enc


def _fires(rule: int, *, without: Sequence[int] = (), no_deny: bool = False) -> Cond:
    """The last action fires ``rule``, fires none of ``without`` and (optionally) no deny at all."""

    def cond(enc: Encoding) -> z3.BoolRef:
        a = enc.acts[-1]
        extra = [z3.Not(a.deny[0])] if no_deny else []
        return z3.And(a.fired[(0, rule)], *extra, *[z3.Not(a.fired[(0, o)]) for o in without])

    return cond


def _same_kind(cp: CheckedPolicy, rule: int, kind: RuleKind) -> list[int]:
    return [x.index for x in cp.policy.rules if x.index != rule and x.kind is kind]


def _always_with(cp: CheckedPolicy, facts: AnalysisFacts, rule: int, others: Sequence[int], n: int, *,
                 budget: Budget) -> tuple[int, ...]:  # fmt: skip
    """The rules among ``others`` that fire whenever ``rule`` fires (each on its own, within the bound)."""
    return tuple(
        o for o in others if _query(cp, facts, n, _fires(rule, without=[o]), budget)[0].status is SmtStatus.UNSAT
    )


def _unreachable(cp: CheckedPolicy, facts: AnalysisFacts, proto: RuleResult, n_max: int, budget: Budget) -> RuleResult:
    """The rule cannot fire within n_max priors: unsatisfiable outright, or a sequence-bound UNKNOWN."""
    relaxed, _ = _query(cp, facts, n_max, _fires(proto.rule), budget, relax=True)
    if relaxed.status is SmtStatus.UNSAT:
        return replace(proto, status=RuleStatus.UNSATISFIABLE, detail="the condition cannot hold for any history")
    return replace(proto, unknown_reason=UnknownReason.SEQUENCE_BOUND,
                   detail=f"the rule cannot fire within {n_max} prior actions; a longer history might make it fire "
                          "(and might show it shadowed or live)")  # fmt: skip


def _shadowed(cp: CheckedPolicy, facts: AnalysisFacts, proto: RuleResult, n_max: int, budget: Budget) -> RuleResult:
    """It fires but never takes effect: find the denies that shadow it and a minimal replayed witness."""
    by = _always_with(cp, facts, proto.rule, _same_kind(cp, proto.rule, RuleKind.DENY), n_max, budget=budget)
    for n in range(n_max + 1):
        res, enc = _query(cp, facts, n, _fires(proto.rule), budget)
        if res.status is not SmtStatus.SAT:
            continue
        w = _decode(enc, res.model, cp, RateMode.CURRENT)
        rp = replay(cp, w)
        if rp.ok and w.actions[-1].expected is DecisionOutcome.DENY and _fires_in_runtime(cp, w, proto.rule):
            return replace(proto, status=RuleStatus.SHADOWED, by_rules=by, witness=w, replay=rp, prior_actions=n,
                           detail="it fires, but a deny always overrides it")  # fmt: skip
        return replace(proto, witness=w, replay=rp, unknown_reason=UnknownReason.NOT_REPRODUCED,
                       detail=rp.detail or "rule did not fire in the runtime")  # fmt: skip
    return replace(proto, unknown_reason=UnknownReason.INTERNAL_ERROR,
                   detail="reachable at the bound but no witness found when minimising")  # fmt: skip


def _classify(  # noqa: PLR0911 - one return per classification outcome
    cp: CheckedPolicy, facts: AnalysisFacts, proto: RuleResult, n_max: int, budget: Budget
) -> RuleResult:
    rule, kind = proto.rule, proto.kind
    reach, _ = _query(cp, facts, n_max, _fires(rule), budget)
    if reach.status is SmtStatus.UNKNOWN:
        return replace(proto, unknown_reason=reach.unknown_reason, detail=reach.detail)
    if reach.status is SmtStatus.UNSAT:
        return _unreachable(cp, facts, proto, n_max, budget)
    if kind is RuleKind.DENY:  # takes effect unless another deny always fires with it
        effect = _fires(rule, without=_same_kind(cp, rule, RuleKind.DENY))
    else:  # an allow or approval takes effect only when no deny fires
        effect = _fires(rule, no_deny=True)
    live, _ = _query(cp, facts, n_max, effect, budget)
    if live.status is SmtStatus.UNKNOWN:
        return replace(proto, unknown_reason=live.unknown_reason, detail=live.detail)
    if live.status is SmtStatus.UNSAT and kind is RuleKind.DENY:
        by = _always_with(cp, facts, rule, _same_kind(cp, rule, RuleKind.DENY), n_max, budget=budget)
        return replace(
            proto, status=RuleStatus.REDUNDANT, by_rules=by, detail="whenever it fires another deny fires too"
        )
    if live.status is SmtStatus.UNSAT:
        return _shadowed(cp, facts, proto, n_max, budget)
    allows = _same_kind(cp, rule, RuleKind.ALLOW)
    if kind is RuleKind.ALLOW and allows:
        only, _ = _query(cp, facts, n_max, _fires(rule, without=allows, no_deny=True), budget)
        if only.status is SmtStatus.UNSAT:
            return replace(proto, status=RuleStatus.REDUNDANT,
                           detail="whenever it would allow, another allow rule allows too")  # fmt: skip
    return replace(proto, status=RuleStatus.LIVE)


def check_rule(cp: CheckedPolicy, facts: AnalysisFacts, rule: int, n_max: int = DEFAULT_CONSISTENCY_N,
               budget: Budget = Budget()) -> RuleResult:  # fmt: skip
    """Classify one rule over every sequence of up to ``n_max`` prior actions followed by one action.

    Monotone in the number of priors (an extra prior can be placed outside every window), so each question is one
    query at ``n_max`` priors; witnesses are then minimised over 0..n_max priors.
    """
    r = cp.policy.rules[rule]
    proto = RuleResult(rule=rule, kind=r.kind, text=r.text, status=RuleStatus.UNKNOWN, bound=n_max)
    try:
        return _classify(cp, facts, proto, n_max, budget)
    except EncodingError as e:
        return replace(proto, unknown_reason=UnknownReason.UNSUPPORTED_FEATURE, detail=str(e))


def _fires_in_runtime(cp: CheckedPolicy, w: Witness, rule: int) -> bool:
    """Re-evaluate the last witness action with the runtime evaluator over its counted history."""
    e = GuardEngine(Store(make_engine()))
    e.activate(cp, T0 - timedelta(days=3650))
    compiled = CompiledPolicy.of(cp)
    history: list[Rec] = []
    for wa in w.actions[:-1]:
        d = e.decide(wa.action, wa.context).decision
        if d.outcome in (DecisionOutcome.ALLOW, DecisionOutcome.HOLD):
            rec = normalize(wa.action, cp.binding, wa.context.now)
            history.append(Rec(rec.id, rec.t_us, rec.actor, rec.tool, rec.fields,
                               compiled.conversions_for(rec, wa.context), rec.tx))  # fmt: skip
    last = w.actions[-1]
    rec = normalize(last.action, cp.binding, last.context.now)
    ev = compiled.evaluate(rec, history, last.context)
    return any(x.index == rule for x in (*ev.denies, *ev.approvals, *ev.allows))


@dataclass(frozen=True)
class ConsistencyReport:
    rules: tuple[RuleResult, ...]
    nothing_allowed: bool | None  # True: no action can ever be allowed within the bound (None: unknown)
    bound: int

    @property
    def contradictions(self) -> tuple[RuleResult, ...]:
        return tuple(r for r in self.rules if r.is_contradiction)


def _allowed(enc: Encoding) -> z3.BoolRef:
    return enc.acts[-1].allow[0]


def check_consistency(cp: CheckedPolicy, facts: AnalysisFacts, n_max: int = DEFAULT_CONSISTENCY_N,
                      budget: Budget = Budget()) -> ConsistencyReport:  # fmt: skip
    results = tuple(check_rule(cp, facts, r.index, n_max, budget) for r in cp.policy.rules)
    try:
        res, _ = _query(cp, facts, n_max, _allowed, budget)
        nothing: bool | None = None if res.status is SmtStatus.UNKNOWN else res.status is SmtStatus.UNSAT
    except EncodingError:
        nothing = None
    return ConsistencyReport(results, nothing, n_max)


# ---- coverage gaps ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Coverage:
    unmentioned_fields: tuple[str, ...]
    unmentioned_currencies: tuple[str, ...]
    uncovered_tools: tuple[str, ...]


def coverage(cp: CheckedPolicy, tools: Sequence[str] = ()) -> Coverage:
    """Fields, currencies and tools no rule mentions (spec 5.3). Tools: those offered but governed by no policy."""
    mentioned_cur: set[str] = set(cp.convert_targets)
    for m in cp.money_literals.values():
        mentioned_cur.add(m.asset.code)

    def walk(e: Any) -> None:
        if isinstance(e, StrLit):
            mentioned_cur.add(e.value)
        if isinstance(e, MoneyLit):
            mentioned_cur.add(e.asset)
        for v in getattr(type(e), "__slots__", ()):
            x = getattr(e, v, None)
            if isinstance(x, tuple):
                for y in x:
                    walk(y)
            elif hasattr(x, "span"):
                walk(x)

    for r in cp.policy.rules:
        walk(r.when)
    fields = tuple(sorted(n for n in cp.binding.fields if n not in cp.referenced_fields))
    assets = set().union(*(s.assets for s in cp.binding.fields.values())) if cp.binding.fields else set()
    currencies = tuple(sorted(a for a in assets if a not in mentioned_cur))
    covered = {cp.binding.target}
    return Coverage(fields, currencies, tuple(sorted(t for t in tools if t not in covered)))


# ---- diff between policy versions ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class DiffResult:
    status: str  # "differs" | "equivalent_within_bound" | "unknown"
    witness: Witness | None = None
    old: DecisionOutcome | None = None
    new: DecisionOutcome | None = None
    detail: str = ""
    bound: int = 0


def diff(old: CheckedPolicy, new: CheckedPolicy, facts: AnalysisFacts, n_max: int = 2,
         budget: Budget = Budget()) -> DiffResult:  # fmt: skip
    """Find an action (after up to ``n_max`` priors) the two versions decide differently, each with its own history."""
    for n in range(n_max + 1):
        try:
            enc = Encoding([old, new], facts, n + 1)
        except (EncodingError, ValueError) as e:
            return DiffResult("unknown", detail=str(e), bound=n_max)
        a = enc.acts[-1]
        same = z3.And(a.allow[0] == a.allow[1], a.hold[0] == a.hold[1])
        enc.q.add(z3.Not(same))
        r = _solve(enc, budget)
        if r.status is SmtStatus.UNKNOWN:
            return DiffResult("unknown", detail=r.detail, bound=n_max)
        if r.status is SmtStatus.SAT:
            w_old = _decode(enc, r.model, old, RateMode.CURRENT, 0)
            w_new = _decode(enc, r.model, new, RateMode.CURRENT, 1)
            ro, rn = replay(old, w_old), replay(new, w_new)
            if not (ro.ok and rn.ok):
                return DiffResult("unknown", detail=f"witness did not replay: {ro.detail or rn.detail}", bound=n_max)
            return DiffResult("differs", w_new, w_old.actions[-1].expected, w_new.actions[-1].expected, bound=n_max)
    return DiffResult("equivalent_within_bound", bound=n_max)


__all__ = [
    "AnalysisFacts",
    "Budget",
    "ConsistencyReport",
    "Coverage",
    "DiffResult",
    "GoalResult",
    "LoopholeStatus",
    "Replay",
    "RuleResult",
    "RuleStatus",
    "Witness",
    "check_consistency",
    "check_rule",
    "coverage",
    "diff",
    "find_loophole",
    "replay",
]
