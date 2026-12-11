"""Guard for on-chain agent transactions (spec 7): decode, simulate on a pinned fork, decide, remember.

One check:

1. the proposal is decoded into an ``Action`` (an invalid proposal is denied: ``invalid_call``);
2. a retry of an already decided transaction (same chain, sender, nonce) returns the original decision without
   simulating again, and a different transaction reusing that nonce is denied as an idempotency collision;
3. otherwise the transaction is simulated on a fork pinned at the chosen block. A simulation that cannot be run
   faithfully is denied (``simulation_failed``), a transaction that reverts is denied (``simulation_reverted``):
   fail closed either way, nothing is signed;
4. the deterministic engine decides with the simulated post-state (``post_state.invariant``, ``balance_change``)
   plus the owner's facts (allowlists, user). A rule that reads an invariant the simulation could not evaluate is
   UNKNOWN, so the transaction is held, never allowed.

No LLM is on this path (spec 5.4, M8 gate; enforced by tests/unit/test_guard_llm_free.py).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import Column, Integer, MetaData, String, Table, Text, insert, select, update

from qedra.adapters.evm_tx.abi import ERC20_APPROVE, ERC20_BALANCE_OF, ERC20_TRANSFER, ERC20_TRANSFER_FROM
from qedra.adapters.evm_tx.decode import ChainCaller, Decoder, ProposedTx
from qedra.adapters.evm_tx.simulate import ForkSimulator, Simulation, SimulationError
from qedra.adapters.evm_tx.trace import render
from qedra.adapters.payments.guard import Check, Verdict
from qedra.core.models.action import Action
from qedra.core.models.context import ChainFacts, Context, UserFacts
from qedra.core.models.verdict import SystemReason
from qedra.core.runtime.engine import ApprovalRefusedError, GuardEngine
from qedra.core.runtime.record import to_us
from qedra.core.runtime.store import Status

log = logging.getLogger(__name__)

_meta = MetaData()
chain_actions = Table(
    "guard_chain",
    _meta,
    Column("action_id", String, primary_key=True),
    Column("tenant", String, nullable=False),
    Column("tx", Text, nullable=False),  # the proposal as decided (canonical JSON); signed only in this exact form
    Column("block", Integer, nullable=False),  # upstream block the deciding simulation forked
    Column("state", String, nullable=False),  # held | allowed | sending | sent | send_failed | closed
    Column("tx_hash", String, nullable=True),
)


class ChainContextSource(Protocol):
    """The owner's facts for one decision (allowlists, user); the simulated post-state is added by Guard."""

    def __call__(self, action: Action, caller: ChainCaller, now: datetime) -> Context: ...


def static_chain_context(allowlists: Mapping[str, frozenset[str]] | None = None) -> ChainContextSource:
    lists = {k: frozenset(a.lower() for a in v) for k, v in (allowlists or {}).items()}

    def load(action: Action, caller: ChainCaller, now: datetime) -> Context:
        return Context(now=now, user=caller.user, allowlists=lists)

    return load


@dataclass(frozen=True)
class ChainCheck:
    check: Check
    simulation: Simulation | None
    trace: str  # rendered simulation (empty when nothing was simulated)

    @property
    def verdict(self) -> Verdict:
        return self.check.verdict

    @property
    def action_id(self) -> str:
        return self.check.action_id


@dataclass
class ChainGuard:
    engine: GuardEngine
    simulator: ForkSimulator
    decoder: Decoder
    context: ChainContextSource
    labels: Mapping[str, str] = field(default_factory=dict)  # address -> readable name, for traces only
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        _meta.create_all(self.engine.store.engine)
        known = (ERC20_TRANSFER, ERC20_TRANSFER_FROM, ERC20_APPROVE, ERC20_BALANCE_OF)
        self._names = {fn.selector: fn.name for fn in known}
        self._names |= {fn.selector: fn.name for fns in self.decoder.functions.values() for fn in fns}

    # ---- decisions -------------------------------------------------------------------------------------------------

    def check(self, tx: ProposedTx, caller: ChainCaller, block: int | None = None) -> ChainCheck:
        now = self.clock()
        action = self.decoder.action(tx, caller, now)
        try:
            ctx = self.context(action, caller, now)
        except Exception as e:
            log.warning("context unavailable for chain tx: %s", type(e).__name__)
            return self._denied(action, now, SystemReason.CONTEXT_UNAVAILABLE, _brief(e))
        if self.engine.has_prior(action):  # a retry or a nonce collision: decided without simulating again
            return ChainCheck(Check.of(self.engine.decide(action, ctx)), None, "")
        try:
            sim = self.simulator.simulate(tx, block)
        except SimulationError as e:
            return self._denied(action, now, SystemReason.SIMULATION_FAILED, _brief(e))
        trace = render(sim, self._names, self.labels)
        if not sim.success:
            r = self.engine.record_denial(action, now, SystemReason.SIMULATION_REVERTED, sim.revert_reason or "")
            return ChainCheck(Check.of(r), sim, trace)
        result = self.engine.decide(action, ctx.model_copy(update={"chain": _facts(sim)}))
        chk = Check.of(result)
        if result.duplicate_of is None and chk.verdict in {Verdict.ALLOW, Verdict.HOLD}:
            self._remember(action, tx, sim.block, "held" if chk.verdict is Verdict.HOLD else "allowed")
        return ChainCheck(chk, sim, trace)

    # ---- approvals -------------------------------------------------------------------------------------------------

    def approve(self, tenant: str, action_id: str, approver: UserFacts, caller: ChainCaller) -> ChainCheck:
        """Re-simulate the held transaction at the current head, then let the engine re-decide (spec 5.4).

        ``caller`` must be the original proposer (the engine re-decides for that principal). The approval is not
        recorded (``ApprovalRefusedError``) when the transaction can no longer be simulated or now reverts: the
        approver sees why and can reject it.
        """
        row = self._row(tenant, action_id)
        if row["state"] != "held":
            raise ApprovalRefusedError("no held transaction with that id")
        tx = ProposedTx.model_validate_json(str(row["tx"]))
        now = self.clock()
        action = self.decoder.action(tx, caller, now).model_copy(update={"id": action_id})
        try:
            ctx = self.context(action, caller, now)
            sim = self.simulator.simulate(tx)
        except Exception as e:
            raise ApprovalRefusedError(f"could not re-check the transaction: {_brief(e)}") from e
        if not sim.success:
            raise ApprovalRefusedError(f"the transaction now reverts: {sim.revert_reason}")
        chk = Check.of(self.engine.approve(tenant, action_id, approver, ctx.model_copy(update={"chain": _facts(sim)})))
        with self.engine.store.tx() as conn:
            q = update(chain_actions).where(chain_actions.c.action_id == action_id, chain_actions.c.state == "held")
            if chk.verdict is Verdict.ALLOW:
                conn.execute(q.values(state="allowed", block=sim.block))
            elif chk.verdict is Verdict.DENY:
                conn.execute(q.values(state="closed"))
        return ChainCheck(chk, sim, render(sim, self._names, self.labels))

    def reject(self, tenant: str, action_id: str, approver: UserFacts) -> Check:
        chk = Check.of(self.engine.reject(tenant, action_id, approver, Context(now=self.clock(), user=approver)))
        with self.engine.store.tx() as conn:
            conn.execute(update(chain_actions).where(chain_actions.c.action_id == action_id).values(state="closed"))
        return chk

    # ---- sending (used by GuardedSigner) ---------------------------------------------------------------------------

    def claim(self, tenant: str, action_id: str) -> tuple[ProposedTx, int, str | None]:
        """Claim an allowed transaction for signing, exactly once. Returns (tx, decision block, hash if already sent).

        Raises ``ApprovalRefusedError`` if the engine does not hold the action as ALLOWED, or another signer is
        sending it, or an earlier send failed (never re-sent automatically: it may have been broadcast).
        """
        with self.engine.store.tx() as conn:
            row = conn.execute(select(chain_actions).where(chain_actions.c.action_id == action_id)).mappings().first()
            eng = self.engine.store.by_id(conn, action_id)
            if row is None or eng is None or row["tenant"] != tenant:
                raise ApprovalRefusedError("no such transaction")
            if eng["status"] != Status.ALLOWED.value:
                raise ApprovalRefusedError(f"the transaction is {eng['status']}, not allowed")
            if row["state"] == "sent":
                return ProposedTx.model_validate_json(row["tx"]), int(row["block"]), row["tx_hash"]
            if row["state"] != "allowed":
                raise ApprovalRefusedError(f"the transaction cannot be sent (state {row['state']})")
            claimed = conn.execute(
                update(chain_actions)
                .where(chain_actions.c.action_id == action_id, chain_actions.c.state == "allowed")
                .values(state="sending")
            )
            if claimed.rowcount != 1:
                raise ApprovalRefusedError("another signer is sending this transaction")
        return ProposedTx.model_validate_json(row["tx"]), int(row["block"]), None

    def unclaim(self, action_id: str) -> None:
        """Return a claimed transaction that was NOT handed to the wallet (e.g. its decision was stale)."""
        with self.engine.store.tx() as conn:
            conn.execute(
                update(chain_actions)
                .where(chain_actions.c.action_id == action_id, chain_actions.c.state == "sending")
                .values(state="allowed")
            )

    def record_send(self, tenant: str, action_id: str, tx_hash: str | None, error: str = "") -> None:
        state = "sent" if tx_hash else "send_failed"
        with self.engine.store.tx() as conn:
            conn.execute(
                update(chain_actions).where(chain_actions.c.action_id == action_id).values(state=state, tx_hash=tx_hash)
            )
            payload = {"action_id": action_id, "ok": bool(tx_hash), "tx_hash": tx_hash, "detail": error[:200]}
            self.engine.store.append_audit(conn, tenant, to_us(self.clock()), "executed", payload)

    # ---- internals -------------------------------------------------------------------------------------------------

    def _denied(self, action: Action, now: datetime, why: SystemReason, detail: str) -> ChainCheck:
        return ChainCheck(Check.of(self.engine.record_denial(action, now, why, detail)), None, "")

    def _remember(self, action: Action, tx: ProposedTx, block: int, state: str) -> None:
        with self.engine.store.tx() as conn:
            conn.execute(
                insert(chain_actions).values(action_id=action.id, tenant=action.tenant, block=block, state=state,
                                             tx=json.dumps(tx.model_dump(mode="json", by_alias=True), sort_keys=True))
            )  # fmt: skip

    def _row(self, tenant: str, action_id: str) -> Mapping[str, Any]:
        with self.engine.store.tx() as conn:
            row = conn.execute(select(chain_actions).where(chain_actions.c.action_id == action_id)).mappings().first()
        if row is None or row["tenant"] != tenant:
            raise ApprovalRefusedError("no held transaction with that id")
        return dict(row)


def _facts(sim: Simulation) -> ChainFacts:
    return ChainFacts(invariants=dict(sim.invariants_post), balance_changes=dict(sim.balance_changes), block=sim.block)


def _brief(e: Exception) -> str:
    first = str(e).splitlines()[0] if str(e) else ""
    return f"{type(e).__name__}: {first}"[:200]
