"""Guard's runtime decision engine (spec 5.4). Deterministic, LLM-free, fail-closed.

``decide`` answers one proposed action: ALLOW, DENY or HOLD. Every path that is not a clean evaluation (no policy,
schema violation, missing fact, engine error, storage error) ends in DENY or HOLD, never ALLOW.

Decision rule (docs/PLX.md Section 4; declaration order never changes the outcome):
1. any deny rule fires                         -> DENY (reason: the lowest-index firing deny rule)
2. any rule could not be evaluated (unknown)   -> HOLD (unknown reason); a human retry re-decides
3. no allow rule fires                         -> DENY default_deny (even if an approval rule fired: approving
                                                  could never release it)
4. approval rules fire                         -> HOLD until approvers cover ALL their roles (AND), then re-decide
5. otherwise                                   -> ALLOW

Idempotency (spec 5.4): the same (tenant, actor, tool, key) with identical canonical arguments returns the original
action's current decision and is counted once; the same key with different arguments is denied as
``idempotency_collision`` and not counted. On-chain the key is (chain_id, from, nonce).

Approvals: the approver must not be the maker (the acting agent or the user it acts for) unless the policy says
``allow_self_approval``; one approver holding several required roles covers them all. When the last role is covered
the action is re-decided against the current policy and state, without its own held record in ``prev``; the approval
fails unless that re-decision is "allow given these approvals". A released action counts in windows from its
release time.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection

from qedra.core.models.action import Action, ChainTxTarget, canonical_json
from qedra.core.models.context import Context, UserFacts
from qedra.core.models.evidence import RuleBlockEvidence
from qedra.core.models.rule import RuleRef, SourceSpan
from qedra.core.models.verdict import Decision, DecisionOutcome, SystemReason, UnknownReason
from qedra.core.plx.ast import Rule, TargetKind
from qedra.core.plx.types import CheckedPolicy
from qedra.core.runtime.evaluator import CompiledPolicy, Evaluation, Window
from qedra.core.runtime.record import (
    Rec,
    SchemaViolationError,
    decode_rec,
    encode_rec,
    mask,
    masked_fields,
    normalize,
    target_of,
    to_us,
)
from qedra.core.runtime.store import COUNTED, Status, Store

log = logging.getLogger("qedra.guard")
RETENTION_MARGIN = timedelta(hours=24)  # spec 5.4: keys kept for the longest window + 24h
_STATUS = {
    DecisionOutcome.ALLOW: Status.ALLOWED,
    DecisionOutcome.DENY: Status.DENIED,
    DecisionOutcome.HOLD: Status.HELD,
}


class ApprovalRefusedError(ValueError):
    """An approval or rejection that does not count (wrong roles, maker-checker, not held). Audit-logged."""


@dataclass(frozen=True, slots=True)
class GuardResult:
    decision: Decision
    status: Status | None  # None only when nothing could be stored (storage failure): still a DENY
    duplicate_of: str | None = None  # set when the call was an idempotent retry of an earlier action


def identity_hash(action: Action) -> str:
    """What makes two calls "the same action" for idempotency: the arguments AND the target.

    For a tool call the target is the tool; for a chain transaction it is the transaction itself (to, value, data).
    Arguments alone would make two different transactions with one nonce look like a retry.
    """
    target = action.target.model_dump(mode="json", by_alias=True, exclude={"tx_hash"})
    return hashlib.sha256(canonical_json({"args": action.arguments, "target": target}).encode()).hexdigest()


def _ref(cp: CheckedPolicy, r: Rule) -> RuleRef:
    span = SourceSpan(line=r.span.line, column=r.span.column)
    return RuleRef(policy=cp.policy.name, policy_version=cp.version, rule_index=r.index, text=r.text, span=span)


def _by_index(rules: tuple[Rule, ...]) -> list[Rule]:
    return sorted(rules, key=lambda r: r.index)


def decide_outcome(
    cp: CheckedPolicy,
    ev: Evaluation,
    *,
    action_id: str,
    now: datetime,
    inputs: dict[str, Any],
    approved: frozenset[str],
) -> Decision:
    """The decision rule (module docstring). Pure: the same evaluation always gives the same decision."""
    base: dict[str, Any] = {"action_id": action_id, "policy_version": cp.version, "decided_at": now}
    if ev.denies:
        denies = _by_index(ev.denies)
        return Decision.model_validate(
            {
                **base,
                "outcome": DecisionOutcome.DENY,
                "reason": denies[0].reason,
                "fired": tuple(_ref(cp, r) for r in denies),
                "evidence": tuple(RuleBlockEvidence(rule=_ref(cp, r), inputs=inputs) for r in denies),
            }
        )
    roles = frozenset(r.role for r in ev.approvals if r.role)
    approvals = _by_index(ev.approvals)
    if ev.unknown:
        rule, why, detail = min(ev.unknown, key=lambda u: u[0].index)
        return Decision.model_validate(
            {
                **base,
                "outcome": DecisionOutcome.HOLD,
                "unknown_reason": why,
                "required_roles": roles,
                "reason": f"rule {rule.index} could not be evaluated: {detail}",
                "fired": tuple(_ref(cp, r) for r in approvals),
            }
        )
    if not ev.allows:
        return Decision.model_validate(
            {
                **base,
                "outcome": DecisionOutcome.DENY,
                "system_reason": SystemReason.DEFAULT_DENY,
                "reason": "no allow rule matched",
            }
        )
    if roles - approved:
        return Decision.model_validate(
            {
                **base,
                "outcome": DecisionOutcome.HOLD,
                "required_roles": roles,
                "reason": "approval required",
                "fired": tuple(_ref(cp, r) for r in approvals),
                "evidence": tuple(RuleBlockEvidence(rule=_ref(cp, r), inputs=inputs) for r in approvals),
            }
        )
    fired = tuple(_ref(cp, r) for r in approvals + _by_index(ev.allows))
    return Decision.model_validate({**base, "outcome": DecisionOutcome.ALLOW, "fired": fired})


def _system_deny(action_id: str, now: datetime, why: SystemReason, detail: str, version: str = "-") -> Decision:
    return Decision(
        action_id=action_id,
        outcome=DecisionOutcome.DENY,
        policy_version=version,
        decided_at=now,
        system_reason=why,
        reason=detail,
    )


def _closed(held: Decision, now: datetime, why: SystemReason, detail: str) -> Decision:
    """A held action that ends without executing (expired or rejected)."""
    return Decision(
        action_id=held.action_id,
        outcome=DecisionOutcome.DENY,
        policy_version=held.policy_version,
        decided_at=now,
        system_reason=why,
        reason=detail,
        fired=held.fired,
    )


PRUNE_SLACK_US = 3600 * 1_000_000  # the window cache keeps an extra hour, so slightly older "now"s need no reload
US = 1_000_000


@dataclass
class _Cached:
    window: Window
    rev: int  # every row change up to this revision is reflected
    horizon_us: int  # every counted action with t_us > horizon_us is present


class GuardEngine:
    def __init__(self, store: Store, hold_ttl: timedelta = timedelta(hours=24)) -> None:
        self.store = store
        self.hold_ttl = hold_ttl
        self._policies: dict[tuple[TargetKind, str], CompiledPolicy] = {}
        self._lock = threading.Lock()
        self._windows: dict[tuple[str, str], _Cached] = {}

    # ---- policies ---------------------------------------------------------------------------------------------

    def activate(self, cp: CheckedPolicy, now: datetime) -> None:
        """Make a checked policy the active one for its tool or chain (audit-logged, with its source)."""
        compiled = CompiledPolicy.of(cp)
        payload = {
            "policy": cp.policy.name,
            "version": cp.version,
            "target": cp.binding.target,
            "source": cp.policy.source,
        }
        with self._lock, self.store.tx() as conn:
            self.store.append_audit(conn, "*", to_us(now), "policy_activated", payload)
            self._policies[(cp.binding.target_kind, cp.binding.target)] = compiled

    def active_policies(self) -> list[CheckedPolicy]:
        return [p.checked for p in self._policies.values()]

    def active(self, kind: TargetKind, target: str) -> CheckedPolicy | None:
        p = self._policies.get((kind, target))
        return p.checked if p else None

    # ---- decisions --------------------------------------------------------------------------------------------

    def decide(self, action: Action, ctx: Context) -> GuardResult:
        with self._lock:
            try:
                return self._decide(action, ctx)
            except Exception:  # fail closed: any error is a DENY
                log.exception("guard engine error deciding action %s", action.id)
                return self._engine_error(action, ctx)

    def _decide(self, action: Action, ctx: Context) -> GuardResult:
        kind, target = target_of(action)
        policy = self._policies.get((kind, target))
        if policy is None:
            d = _system_deny(action.id, ctx.now, SystemReason.NO_POLICY, f"no active policy for {target}")
            return self._store_early_deny(action, ctx, d, target)
        cp = policy.checked
        try:
            rec = normalize(action, cp.binding, ctx.now)
        except SchemaViolationError as e:
            d = _system_deny(action.id, ctx.now, SystemReason.SCHEMA_VIOLATION, str(e), cp.version)
            return self._store_early_deny(action, ctx, d, target)
        dedup = action.dedup_key()
        dkey = canonical_json(list(dedup)) if dedup else None
        args_hash = identity_hash(action)
        with self.store.tx() as conn:
            orig = self.store.by_dedup(conn, dkey) if dkey is not None else None
            if orig is not None and not self._nonce_free(conn, action, rec, orig, args_hash):
                return self._repeat(conn, action, ctx, rec, cp, orig, args_hash)
            history = self._history(conn, action.tenant, target, rec.t_us, cp)
            ev = policy.evaluate(rec, history, ctx)
            d = decide_outcome(
                cp, ev, action_id=action.id, now=ctx.now, inputs=masked_fields(rec, cp.binding), approved=frozenset()
            )
            status = _STATUS[d.outcome]
            rec = replace(rec, conv=policy.conversions_for(rec, ctx))
            self._insert(conn, action, rec, ctx, d, status=status, dkey=dkey, version=cp.version)
            self._audit(conn, action.tenant, args_hash, rec, cp, d, ev)
            return GuardResult(d, status)

    def _repeat(  # noqa: PLR0917
        self,
        conn: Connection,
        action: Action,
        ctx: Context,
        rec: Rec,
        cp: CheckedPolicy,
        orig: dict[str, Any],
        args_hash: str,
    ) -> GuardResult:
        """Same idempotency key as an earlier action: a retry, or a collision."""
        now_us = rec.t_us
        if orig["args_hash"] == args_hash and orig["actor"] == action.actor.id:
            d0 = Decision.model_validate_json(orig["decision"])
            payload = {"action_id": action.id, "original": orig["id"], "outcome": d0.outcome.value}
            self.store.append_audit(conn, action.tenant, now_us, "idempotent_retry", payload)
            return GuardResult(d0, Status(orig["status"]), duplicate_of=orig["id"])
        d = _system_deny(
            action.id,
            ctx.now,
            SystemReason.IDEMPOTENCY_COLLISION,
            "idempotency key reused with different arguments",
            cp.version,
        )
        self._insert(conn, action, rec, ctx, d, status=Status.DENIED, dkey=None, version=cp.version)
        self._audit(conn, action.tenant, args_hash, rec, cp, d, None, extra={"collides_with": orig["id"]})
        return GuardResult(d, Status.DENIED)

    def _nonce_free(self, conn: Connection, action: Action, rec: Rec, orig: dict[str, Any], args_hash: str) -> bool:
        """On-chain only: a nonce whose earlier transaction was never signed (denied, rejected, expired) is free.

        The chain itself never consumed that nonce, so the agent must be able to propose a different transaction
        with it. The earlier record keeps its decision and audit entry; only its claim on the key is released.
        A nonce held by an ALLOWED or HELD transaction stays taken: a different transaction for it is a collision.
        """
        if not isinstance(action.target, ChainTxTarget) or orig["args_hash"] == args_hash:
            return False
        if orig["status"] not in {Status.DENIED.value, Status.REJECTED.value, Status.EXPIRED.value}:
            return False
        self.store.release_dedup(conn, orig["id"])
        payload = {"action_id": action.id, "previous": orig["id"], "previous_status": orig["status"]}
        self.store.append_audit(conn, action.tenant, rec.t_us, "nonce_reused", payload)
        return True

    def _history(  # noqa: PLR0917
        self, conn: Connection, tenant: str, tool: str, now_us: int, cp: CheckedPolicy, exclude: str | None = None
    ) -> Window:
        """The counted prior actions an aggregate may need, from the per-(tenant, tool) window cache.

        The cache is brought up to date inside the caller's write transaction by reading only rows whose revision is
        newer than the last one seen (inserts, approvals, expiries; also those of other Guard instances on the same
        database). Each aggregate still filters by its own window, so extra (older) actions never change a result.
        """
        if cp.max_window_seconds == 0:
            return Window()
        since = now_us - cp.max_window_seconds * US
        key = (tenant, tool)
        c = self._windows.get(key)
        if c is None or since < c.horizon_us:  # first use, or asked further back than the cache holds: reload
            rev = self.store.max_rev(conn, tenant, tool)
            rows = self.store.history(conn, tenant, tool, since)
            c = self._windows[key] = _Cached(Window(decode_rec(json.loads(raw), t) for _, t, raw in rows), rev, since)
        else:
            for aid, t_us, status, raw, rev in self.store.changes(conn, tenant, tool, c.rev):
                if status in COUNTED and t_us > c.horizon_us:
                    c.window.put(decode_rec(json.loads(raw), t_us))
                else:
                    c.window.drop(aid)
                c.rev = rev
            if since - c.horizon_us > 2 * PRUNE_SLACK_US:  # prune about once an hour of decision time
                c.horizon_us = since - PRUNE_SLACK_US
                c.window.prune(c.horizon_us)
        return c.window.without(exclude) if exclude is not None else c.window

    def _insert(
        self,
        conn: Connection,
        action: Action,
        rec: Rec,
        ctx: Context,
        d: Decision,
        *,
        status: Status,
        dkey: str | None,
        version: str,
    ) -> None:
        self.store.insert_action(
            conn,
            id=action.id,
            tenant=action.tenant,
            actor=action.actor.id,
            tool=rec.tool,
            target_kind=target_of(action)[0].value,
            t_us=rec.t_us,
            status=status.value,
            dedup_key=dkey,
            args_hash=identity_hash(action),
            record=json.dumps(encode_rec(rec)),
            user=ctx.user.model_dump_json() if ctx.user else None,
            required_roles=json.dumps(sorted(d.required_roles)),
            expires_us=to_us(ctx.now + self.hold_ttl) if status is Status.HELD else None,
            policy_version=version,
            decision=d.model_dump_json(),
        )

    def has_prior(self, action: Action) -> bool:
        """Whether ``decide`` would answer from an earlier action with the same key (a retry or a collision).

        False when there is none, or (on-chain) when the earlier transaction was never signed and differs, so its
        nonce is free and ``decide`` evaluates the new transaction afresh (see ``_nonce_free``).
        """
        dedup = action.dedup_key()
        if not dedup:
            return False
        with self.store.tx() as conn:
            orig = self.store.by_dedup(conn, canonical_json(list(dedup)))
        if orig is None:
            return False
        freed = {Status.DENIED.value, Status.REJECTED.value, Status.EXPIRED.value}
        return not (
            isinstance(action.target, ChainTxTarget)
            and orig["args_hash"] != identity_hash(action)
            and orig["status"] in freed
        )

    def record_denial(self, action: Action, now: datetime, reason: SystemReason, detail: str) -> GuardResult:
        """Deny ``action`` without evaluating a policy (the caller could not supply what a decision needs).

        Stored and audit-logged like any early deny, never counted in aggregates. Fails closed like ``decide``.
        """
        ctx = Context(now=now)
        with self._lock:
            try:
                d = _system_deny(action.id, now, reason, detail)
                return self._store_early_deny(action, ctx, d, target_of(action)[1])
            except Exception:
                log.exception("could not record the denial of action %s", action.id)
                return self._engine_error(action, ctx)

    def _store_early_deny(self, action: Action, ctx: Context, d: Decision, target: str) -> GuardResult:
        """A DENY decided before evaluation (no policy, schema violation). Stored, audited, never counted."""
        rec = Rec(action.id, to_us(ctx.now), action.actor.id, target, {})
        payload = {
            "action_id": action.id,
            "actor": action.actor.id,
            "tool": target,
            "outcome": d.outcome.value,
            "system_reason": d.system_reason.value if d.system_reason else None,
            "reason": d.reason,
            "args_hash": identity_hash(action),
        }
        with self.store.tx() as conn:
            self._insert(conn, action, rec, ctx, d, status=Status.DENIED, dkey=None, version=d.policy_version)
            self.store.append_audit(conn, action.tenant, rec.t_us, "decision", payload)
        return GuardResult(d, Status.DENIED)

    def _engine_error(self, action: Action, ctx: Context) -> GuardResult:
        detail = "engine error while deciding"
        try:
            d = _system_deny(action.id, ctx.now, SystemReason.ENGINE_ERROR, detail)
        except Exception:  # even the context is unusable: still a DENY
            d = Decision.model_construct(
                action_id=action.id,
                outcome=DecisionOutcome.DENY,
                policy_version="-",
                decided_at=datetime.now(UTC),
                system_reason=SystemReason.ENGINE_ERROR,
                reason=detail,
            )
            return GuardResult(d, None)
        try:
            with self.store.tx() as conn:
                payload = {"action_id": action.id, "outcome": "DENY", "detail": detail}
                self.store.append_audit(conn, action.tenant, to_us(ctx.now), "engine_error", payload)
        except Exception:
            log.exception("could not audit the engine error for action %s", action.id)
            return GuardResult(d, None)
        return GuardResult(d, Status.DENIED)

    def _audit(  # noqa: PLR0917
        self,
        conn: Connection,
        tenant: str,
        args_hash: str,
        rec: Rec,
        cp: CheckedPolicy,
        d: Decision,
        ev: Evaluation | None,
        *,
        kind: str = "decision",
        extra: dict[str, Any] | None = None,
    ) -> None:
        facts: dict[str, Any] = {}
        for k, v in (ev.facts if ev else {}).items():
            facts[k] = {mask(i): a for i, a in v.items()} if k == "beneficiary_age_s" else v
        conversions = [
            {
                "from": str(c.source),
                "to": str(c.amount),
                "rate": f"{c.rate.value.numerator}/{c.rate.value.denominator}",
                "rate_as_of": c.rate.as_of.isoformat(),
                "exact_debug": f"{c.exact.numerator}/{c.exact.denominator}",
            }
            for c in (ev.conversions if ev else ())
        ]
        payload: dict[str, Any] = {
            "action_id": rec.id,
            "actor": rec.actor,
            "tool": rec.tool,
            "outcome": d.outcome.value,
            "policy": cp.policy.name,
            "policy_version": cp.version,
            "fired": [{"index": r.rule_index, "text": r.text} for r in d.fired],
            "reason": d.reason,
            "system_reason": d.system_reason.value if d.system_reason else None,
            "unknown_reason": d.unknown_reason.value if d.unknown_reason else None,
            "required_roles": sorted(d.required_roles),
            "inputs": masked_fields(rec, cp.binding),
            "args_hash": args_hash,
            "facts": facts,
            "conversions": conversions,
            **(extra or {}),
        }
        self.store.append_audit(conn, tenant, rec.t_us, kind, payload)

    # ---- approvals --------------------------------------------------------------------------------------------

    def approve(self, tenant: str, action_id: str, approver: UserFacts, ctx: Context) -> GuardResult:
        """Record an approval. Raises ``ApprovalRefusedError`` if it does not count (audit-logged)."""
        with self._lock:
            refused: ApprovalRefusedError | None = None
            try:
                with self.store.tx() as conn:
                    try:
                        return self._approve(conn, tenant, action_id, approver, ctx)
                    except ApprovalRefusedError as e:
                        refused = e
                        payload = {"action_id": action_id, "approver": approver.id, "why": str(e)}
                        self.store.append_audit(conn, tenant, to_us(ctx.now), "approval_refused", payload)
            except Exception:
                log.exception("guard engine error approving action %s", action_id)
                d = Decision(
                    action_id=action_id,
                    outcome=DecisionOutcome.HOLD,
                    policy_version="-",
                    decided_at=ctx.now,
                    unknown_reason=UnknownReason.INTERNAL_ERROR,
                    reason="engine error while approving; the action stays held",
                )
                return GuardResult(d, Status.HELD)
            raise refused

    def approve_many(
        self, tenant: str, action_ids: list[str], approver: UserFacts, ctx: Context
    ) -> list[GuardResult | ApprovalRefusedError]:
        """Bulk approval: each action re-decided individually, in submission order (spec 5.4)."""
        with self.store.engine.connect() as conn:
            order = {r["id"]: r["seq"] for r in self.store.held(conn, tenant)}
        out: list[GuardResult | ApprovalRefusedError] = []
        for aid in sorted(action_ids, key=lambda a: order.get(a, 1 << 62)):
            try:
                out.append(self.approve(tenant, aid, approver, ctx))
            except ApprovalRefusedError as e:
                out.append(e)
        return out

    def _approve(self, conn: Connection, tenant: str, action_id: str, approver: UserFacts, ctx: Context) -> GuardResult:
        now_us = to_us(ctx.now)
        row = self.store.by_id(conn, action_id)
        if row is None or row["tenant"] != tenant:
            raise ApprovalRefusedError("no such action")
        if row["status"] != Status.HELD.value:
            raise ApprovalRefusedError(f"the action is {row['status']}, not held")
        held = Decision.model_validate_json(row["decision"])
        if row["expires_us"] is not None and now_us > row["expires_us"]:
            d = _closed(held, ctx.now, SystemReason.APPROVAL_EXPIRED, "the approval window expired")
            self.store.update_action(conn, action_id, status=Status.EXPIRED.value, decision=d.model_dump_json())
            self.store.append_audit(conn, tenant, now_us, "expired", {"action_id": action_id})
            return GuardResult(d, Status.EXPIRED)
        policy = self._policies.get((TargetKind(row["target_kind"]), row["tool"]))
        if policy is None:
            raise ApprovalRefusedError(f"no active policy for {row['tool']}")
        cp = policy.checked
        principal = UserFacts.model_validate_json(row["user"]) if row["user"] else None
        makers = {row["actor"]} | ({principal.id} if principal else set())
        if approver.id in makers and not cp.policy.allow_self_approval:
            raise ApprovalRefusedError("the approver initiated this action (maker-checker)")
        required = frozenset(json.loads(row["required_roles"]))
        approved = frozenset(json.loads(row["approved_roles"]))
        covers = (approver.roles & required) - approved
        if required - approved and not covers:
            raise ApprovalRefusedError(
                f"the approver holds none of the outstanding roles {sorted(required - approved)}"
            )
        approved |= covers
        approvers = [*json.loads(row["approvers"]), {"id": approver.id, "roles": sorted(covers), "at_us": now_us}]
        self.store.append_audit(
            conn, tenant, now_us, "approval", {"action_id": action_id, "approver": approver.id, "roles": sorted(covers)}
        )
        if required - approved:
            self.store.update_action(
                conn, action_id, approved_roles=json.dumps(sorted(approved)), approvers=json.dumps(approvers)
            )
            return GuardResult(held, Status.HELD)
        # every required role is covered: re-decide against the current policy and state (spec 5.4)
        rec = decode_rec(json.loads(row["record"]), now_us)
        ctx2 = ctx.model_copy(update={"user": principal})
        history = self._history(conn, tenant, row["tool"], now_us, cp, exclude=action_id)
        ev = policy.evaluate(rec, history, ctx2)
        d = decide_outcome(
            cp, ev, action_id=action_id, now=ctx.now, inputs=masked_fields(rec, cp.binding), approved=approved
        )
        status = _STATUS[d.outcome]
        update: dict[str, Any] = {
            "status": status.value,
            "decision": d.model_dump_json(),
            "approved_roles": json.dumps(sorted(approved)),
            "approvers": json.dumps(approvers),
            "policy_version": cp.version,
        }
        if status is Status.ALLOWED:  # it executes now, so it counts from now (never earlier)
            update |= {
                "t_us": now_us,
                "record": json.dumps(encode_rec(replace(rec, conv=policy.conversions_for(rec, ctx2)))),
            }
        elif status is Status.HELD:  # newly required roles, or an unknown fact: still held
            update["required_roles"] = json.dumps(sorted(d.required_roles | required))
        self.store.update_action(conn, action_id, **update)
        self._audit(
            conn,
            tenant,
            row["args_hash"],
            rec,
            cp,
            d,
            ev,
            kind="re_decision",
            extra={"approved_roles": sorted(approved)},
        )
        return GuardResult(d, status)

    def reject(self, tenant: str, action_id: str, approver: UserFacts, ctx: Context) -> GuardResult:
        with self._lock, self.store.tx() as conn:
            row = self.store.by_id(conn, action_id)
            if row is None or row["tenant"] != tenant or row["status"] != Status.HELD.value:
                raise ApprovalRefusedError("no held action with that id")
            required = frozenset(json.loads(row["required_roles"]))
            if required and not (approver.roles & required):
                raise ApprovalRefusedError("only an approver holding a required role can reject")
            held = Decision.model_validate_json(row["decision"])
            d = _closed(held, ctx.now, SystemReason.APPROVAL_REJECTED, f"rejected by {approver.id}")
            self.store.update_action(conn, action_id, status=Status.REJECTED.value, decision=d.model_dump_json())
            payload = {"action_id": action_id, "approver": approver.id}
            self.store.append_audit(conn, tenant, to_us(ctx.now), "rejection", payload)
            return GuardResult(d, Status.REJECTED)

    def expire(self, tenant: str, now: datetime) -> int:
        """Mark held actions past their approval window as expired; they stop counting in aggregates."""
        n = 0
        with self._lock, self.store.tx() as conn:
            for row in self.store.held(conn, tenant):
                if row["expires_us"] is not None and to_us(now) > row["expires_us"]:
                    held = Decision.model_validate_json(row["decision"])
                    d = _closed(held, now, SystemReason.APPROVAL_EXPIRED, "the approval window expired")
                    self.store.update_action(conn, row["id"], status=Status.EXPIRED.value, decision=d.model_dump_json())
                    self.store.append_audit(conn, tenant, to_us(now), "expired", {"action_id": row["id"]})
                    n += 1
        return n

    def min_action_retention(self) -> timedelta:
        """The shortest time finished actions may be kept: the longest active window + 24h (spec 5.4)."""
        longest = max((p.checked.max_window_seconds for p in self._policies.values()), default=0)
        return timedelta(seconds=longest) + RETENTION_MARGIN

    @contextmanager
    def exclusive(self) -> Iterator[Connection]:
        """One transaction under the engine's decision lock (no decision runs meanwhile)."""
        with self._lock, self.store.tx() as conn:
            yield conn

    def purge(self, now: datetime, keep: timedelta | None = None) -> int:
        """Drop finished actions older than ``keep``, never less than :meth:`min_action_retention` (their
        idempotency keys go too). Held actions are never dropped."""
        floor = self.min_action_retention()
        cutoff = now - (floor if keep is None else max(floor, keep))
        with self._lock, self.store.tx() as conn:
            n = self.store.purge(conn, to_us(cutoff))
        self._windows.clear()
        return n
