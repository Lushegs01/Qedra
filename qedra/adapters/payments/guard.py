"""Guard service for off-chain tool calls (spec 8.2): one decision path shared by every enforcement point.

The Python decorator, the HTTP gateway and (through the gateway) the TypeScript MCP proxy and SDK all call
``GuardService``. It turns a proposed tool call into an ``Action``, gathers the facts the rules need, asks the
deterministic engine (no LLM, spec 5.4) and, for a held call, keeps the arguments so the call can be executed
exactly once after the required approvals.

Fail-closed rules (spec rule 4), each tested:

* a call that cannot be represented (e.g. a float amount) is denied and audit-logged (``invalid_call``);
* facts that cannot be loaded deny the call (``context_unavailable``);
* any engine error is a deny (the engine's own guarantee);
* the tool is executed only after an ALLOW, and a held call only after its approval re-decides to ALLOW;
* an error inside the executed tool is reported, never retried by Guard (a retry could pay twice).

The model's explanation of a call is never an input: only the tool name, the arguments and the caller's identity
reach the rules (spec 8.4).
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol

from sqlalchemy import Column, MetaData, String, Table, Text, insert, select, update
from sqlalchemy.engine import Connection

from qedra.core.models.action import Action, ActionKind, Actor, ActorKind, Provenance, ToolTarget
from qedra.core.models.context import Context, UserFacts
from qedra.core.models.verdict import Decision, DecisionOutcome, SystemReason
from qedra.core.runtime.audit_export import export_tenant
from qedra.core.runtime.engine import ApprovalRefusedError, GuardEngine, GuardResult
from qedra.core.runtime.record import to_us
from qedra.core.runtime.store import Status

log = logging.getLogger(__name__)

_meta = MetaData()
pending = Table(
    "guard_pending",
    _meta,
    Column("action_id", String, primary_key=True),
    Column("tenant", String, nullable=False),
    Column("tool", String, nullable=False),
    Column("arguments", Text, nullable=False),  # canonical JSON; stays in the customer's database, never logged
    Column("state", String, nullable=False),  # "held" | "released" | "closed"
)


@dataclass(frozen=True)
class Caller:
    """Who proposes the call. ``user`` is the principal the agent acts for (its role is what ``user.role`` reads)."""

    tenant: str
    agent_id: str
    user: UserFacts | None = None
    agent_kind: ActorKind = ActorKind.AGENT
    session_id: str | None = None
    framework: str | None = None


class ContextSource(Protocol):
    """Loads the facts for one decision: beneficiary records, user facts, rates, allowlists."""

    def __call__(self, action: Action, caller: Caller, now: datetime) -> Context: ...


def static_context(
    beneficiaries: Mapping[str, Any] | None = None,
    rates: tuple[Any, ...] = (),
    allowlists: Mapping[str, frozenset[str]] | None = None,
) -> ContextSource:
    """A ``ContextSource`` over fixed facts (tests, demos, small deployments)."""

    def load(action: Action, caller: Caller, now: datetime) -> Context:
        return Context(now=now, beneficiaries=dict(beneficiaries or {}), user=caller.user, rates=rates,
                       allowlists=dict(allowlists or {}))  # fmt: skip

    return load


class Verdict(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    HOLD = "hold"


@dataclass(frozen=True)
class Check:
    """What an enforcement point needs to know about one decision."""

    action_id: str
    verdict: Verdict
    reason: str | None
    required_roles: frozenset[str]
    duplicate_of: str | None
    decision: Decision

    @classmethod
    def of(cls, r: GuardResult) -> Check:
        d = r.decision
        v = {DecisionOutcome.ALLOW: Verdict.ALLOW, DecisionOutcome.HOLD: Verdict.HOLD}.get(d.outcome, Verdict.DENY)
        if r.status is None:  # nothing could be stored: never act on it
            v = Verdict.DENY
        reason = d.reason or (d.system_reason.value if d.system_reason else None)
        return cls(d.action_id, v, reason, d.required_roles, r.duplicate_of, d)


@dataclass
class GuardService:
    engine: GuardEngine
    context: ContextSource
    idempotency_fields: dict[str, str] = field(default_factory=dict)  # tool -> argument holding the caller's key
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        _meta.create_all(self.engine.store.engine)

    # ---- decisions -------------------------------------------------------------------------------------------------

    def check(
        self, tool: str, arguments: Mapping[str, Any], caller: Caller, *, idempotency_key: str | None = None
    ) -> Check:
        now = self.clock()
        key = idempotency_key
        if key is None and (f := self.idempotency_fields.get(tool)) is not None:
            raw = arguments.get(f)
            key = raw if isinstance(raw, str) and raw else None
        try:
            action = self._action(tool, dict(arguments), caller, now, key)
        except Exception as e:  # e.g. a float amount, a non-JSON value: deny, and keep a record of the attempt
            shell = self._action(tool, {}, caller, now, None)
            return Check.of(self.engine.record_denial(shell, now, SystemReason.INVALID_CALL, _brief(e)))
        try:
            ctx = self.context(action, caller, now)
        except Exception as e:
            log.warning("context unavailable for %s: %s", tool, type(e).__name__)
            return Check.of(self.engine.record_denial(action, now, SystemReason.CONTEXT_UNAVAILABLE, _brief(e)))
        result = self.engine.decide(action, ctx)
        chk = Check.of(result)
        if chk.verdict is Verdict.HOLD and result.duplicate_of is None:
            self._remember(action)
        return chk

    # ---- approvals -------------------------------------------------------------------------------------------------

    def audit(self, tenant: str, after_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        """The tenant's audit entries (inputs already masked at write time), oldest first, for the decision feed."""
        return self.engine.store.audit_since(tenant, after_seq, min(max(limit, 1), 1000))

    def verify_audit(self) -> dict[str, Any]:
        """Recompute the whole hash chain (tamper check). Problems name the sequence number only."""
        problems = self.engine.store.verify_audit()
        return {"ok": not problems, "head": self.engine.store.head(),
                "problems": [{"seq": p.seq, "problem": p.problem} for p in problems]}  # fmt: skip

    def export_audit(self, tenant: str, fmt: str) -> str:
        """The tenant's audit entries (masked at write time) as a verifiable JSON or CSV export (M13)."""
        exp = export_tenant(self.engine.store, tenant)
        return exp.to_csv() if fmt == "csv" else exp.to_json()

    def held(self, tenant: str) -> list[dict[str, Any]]:
        """Held calls awaiting approval, with masked inputs only (what an approvals inbox shows)."""
        with self.engine.store.tx() as conn:
            rows = self.engine.store.held(conn, tenant)
        return [
            {
                "action_id": r["id"],
                "tool": r["tool"],
                "actor": r["actor"],
                "required_roles": json.loads(r["required_roles"]),
                "decision": json.loads(r["decision"]),
            }
            for r in rows
        ]

    def approve(self, tenant: str, action_id: str, approver: UserFacts) -> Check:
        """Record an approval; the engine re-decides against current policy and state (spec 5.4).

        Raises ``ApprovalRefusedError`` when the approval does not count (wrong role, maker-checker, not held).
        """
        action, caller = self._load_action(tenant, action_id)
        now = self.clock()
        try:
            ctx = self.context(action, caller, now)
        except Exception as e:
            raise ApprovalRefusedError(f"facts unavailable, approval not recorded: {_brief(e)}") from e
        chk = Check.of(self.engine.approve(tenant, action_id, approver, ctx))
        if chk.verdict is Verdict.DENY:
            self._close(action_id)
        return chk

    def approve_bulk(self, tenant: str, action_ids: Sequence[str], approver: UserFacts) -> list[dict[str, Any]]:
        """Approve several held calls as a convenience (spec 5.4): each one is approved and re-decided on its own, in
        submission order (whatever order ``action_ids`` lists), so each approved call counts towards the aggregates
        the next one sees. A refusal or error on one never stops the others; each result says what happened."""
        wanted = list(dict.fromkeys(action_ids))
        with self.engine.store.tx() as conn:
            order = {r["id"]: r["seq"] for r in self.engine.store.held(conn, tenant)}
        ordered = sorted(wanted, key=lambda a: (a not in order, order.get(a, 0), wanted.index(a)))
        results: list[dict[str, Any]] = []
        for action_id in ordered:
            try:
                chk = self.approve(tenant, action_id, approver)
            except ApprovalRefusedError as e:
                results.append({"action_id": action_id, "approved": False, "verdict": None, "reason": str(e)})
                continue
            except Exception as e:  # fail closed for this one; the action stays held, the rest go on
                log.exception("bulk approval of %s failed", action_id)
                results.append({"action_id": action_id, "approved": False, "verdict": None,
                                "reason": f"error, not approved: {_brief(e)}"})  # fmt: skip
                continue
            results.append({"action_id": action_id, "approved": chk.verdict is Verdict.ALLOW,
                            "verdict": chk.verdict.value, "reason": chk.reason,
                            "required_roles": sorted(chk.required_roles)})  # fmt: skip
        return results

    def reject(self, tenant: str, action_id: str, approver: UserFacts) -> Check:
        chk = Check.of(self.engine.reject(tenant, action_id, approver, Context(now=self.clock(), user=approver)))
        self._close(action_id)
        return chk

    def release(self, tenant: str, action_id: str, actor: str | None = None) -> tuple[str, dict[str, Any]]:
        """Claim an approved call for execution, exactly once. Returns its tool and arguments.

        Raises ``ApprovalRefusedError`` unless the action is ALLOWED after approval and not yet released.
        """
        with self.engine.store.tx() as conn:
            row = self.engine.store.by_id(conn, action_id)
            if row is None or row["tenant"] != tenant:
                raise ApprovalRefusedError("no such action")
            if actor is not None and row["actor"] != actor:
                raise ApprovalRefusedError("only the agent that proposed the call can release it")
            if row["status"] != Status.ALLOWED.value:
                raise ApprovalRefusedError(f"the action is {row['status']}, not approved")
            claimed = conn.execute(
                update(pending)
                .where(pending.c.action_id == action_id, pending.c.state == "held")
                .values(state="released")
            )
            if claimed.rowcount != 1:
                raise ApprovalRefusedError("the action was already released, or was never held")
            p = conn.execute(select(pending).where(pending.c.action_id == action_id)).mappings().one()
            self.engine.store.append_audit(conn, tenant, to_us(self.clock()), "released", {"action_id": action_id})
        return p["tool"], json.loads(p["arguments"])

    def record_execution(self, tenant: str, action_id: str, ok: bool, detail: str = "") -> None:
        """Audit-log the outcome of executing an allowed or released call (no arguments, no personal data)."""
        with self.engine.store.tx() as conn:
            self.engine.store.append_audit(
                conn,
                tenant,
                to_us(self.clock()),
                "executed",
                {"action_id": action_id, "ok": ok, "detail": detail[:200]},
            )

    # ---- internals -------------------------------------------------------------------------------------------------

    def _action(self, tool: str, args: dict[str, Any], caller: Caller, now: datetime, key: str | None) -> Action:
        roles = caller.user.roles if caller.user else frozenset()
        return Action(
            id=str(uuid.uuid4()),
            kind=ActionKind.TOOL_CALL,
            tenant=caller.tenant,
            actor=Actor(
                id=caller.agent_id,
                kind=caller.agent_kind,
                roles=roles,
                on_behalf_of=caller.user.id if caller.user else None,
            ),
            target=ToolTarget(tool=tool),
            arguments=args,
            timestamp=now,
            idempotency_key=key,
            provenance=Provenance(session_id=caller.session_id, framework=caller.framework),
        )

    def _remember(self, action: Action) -> None:
        with self.engine.store.tx() as conn:
            conn.execute(
                insert(pending).values(action_id=action.id, tenant=action.tenant, tool=_tool(action),
                                       arguments=json.dumps(action.arguments, sort_keys=True), state="held")
            )  # fmt: skip

    def _load_action(self, tenant: str, action_id: str) -> tuple[Action, Caller]:
        """The held call as it was proposed, and its original caller (the engine re-decides for that principal)."""
        with self.engine.store.tx() as conn:
            p = conn.execute(select(pending).where(pending.c.action_id == action_id)).mappings().one_or_none()
            row = self.engine.store.by_id(conn, action_id)
        if p is None or row is None or p["tenant"] != tenant:
            raise ApprovalRefusedError("no held action with that id")
        user = UserFacts.model_validate_json(row["user"]) if row["user"] else None
        caller = Caller(tenant=tenant, agent_id=row["actor"], user=user)
        a = self._action(p["tool"], json.loads(p["arguments"]), caller, self.clock(), None)
        return a.model_copy(update={"id": action_id}), caller

    def _close(self, action_id: str) -> None:
        with self.engine.store.tx() as conn:
            _close(conn, action_id)


def _close(conn: Connection, action_id: str) -> None:
    conn.execute(update(pending).where(pending.c.action_id == action_id).values(state="closed"))


def _tool(action: Action) -> str:
    t = action.target
    if not isinstance(t, ToolTarget):
        raise TypeError("not a tool call")
    return t.tool


def _brief(e: Exception) -> str:
    """Error class and first line only: messages may echo argument values."""
    first = str(e).splitlines()[0] if str(e) else ""
    return f"{type(e).__name__}: {first}"[:200]
