"""Signer wrapper (spec 7.4): the agent's wallet signs only after Guard ALLOWs, and only the exact transaction decided.

``GuardedSigner`` wraps any ``TxSender`` (a function that signs and broadcasts a transaction and returns its hash:
a web3 or wallet client, a hardware signer, a node with an unlocked account in tests). The agent calls
``send_transaction`` instead of its wallet:

* ALLOW → the transaction is sent, once. A retry of an already sent transaction returns the original hash and is
  never broadcast again.
* DENY → ``TxBlockedError`` with the reason and the simulated trace. Nothing is signed.
* HOLD → ``TxHeldError`` with the action id. After the approvals, ``send_approved`` re-checks and sends.

A decision is only acted on while it is fresh: if the chain has moved more than ``max_block_lag`` blocks past the
block the deciding simulation forked, the signer refuses (``StaleDecisionError``) instead of signing against state
it did not check. Ordering between the check and inclusion is not modelled (spec 2A: MEV and ordering).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from qedra.adapters.evm_tx.decode import ChainCaller, ProposedTx
from qedra.adapters.evm_tx.guard import ChainCheck, ChainGuard
from qedra.adapters.payments.guard import Verdict

TxSender = Callable[[ProposedTx], str]


class GuardSignerError(RuntimeError):
    pass


class TxBlockedError(GuardSignerError):
    def __init__(self, result: ChainCheck) -> None:
        super().__init__(f"blocked by Guard: {result.check.reason}")
        self.result = result
        self.trace = result.trace


class TxHeldError(GuardSignerError):
    def __init__(self, result: ChainCheck) -> None:
        roles = ", ".join(sorted(result.check.required_roles)) or "an approver"
        super().__init__(f"held for approval by {roles}: {result.check.reason}")
        self.result = result
        self.action_id = result.action_id


class StaleDecisionError(GuardSignerError):
    pass


@dataclass
class GuardedSigner:
    guard: ChainGuard
    sender: TxSender
    caller: ChainCaller
    max_block_lag: int = 1

    def send_transaction(self, tx: ProposedTx) -> str:
        result = self.guard.check(tx, self.caller)
        if result.verdict is Verdict.HOLD:
            raise TxHeldError(result)
        if result.verdict is not Verdict.ALLOW:
            raise TxBlockedError(result)
        return self._send(result.action_id)

    def send_approved(self, action_id: str) -> str:
        """Send a held transaction whose approvals completed (Guard re-simulated it at approval time)."""
        return self._send(action_id)

    def _send(self, action_id: str) -> str:
        tenant = self.caller.tenant
        tx, block, sent = self.guard.claim(tenant, action_id)
        if sent is not None:
            return sent  # already broadcast: never sign twice
        try:
            head = self.guard.simulator.head()
        except Exception as e:
            self.guard.unclaim(action_id)
            raise StaleDecisionError(f"cannot read the chain head, not signing: {type(e).__name__}") from e
        if head - block > self.max_block_lag:
            self.guard.unclaim(action_id)
            raise StaleDecisionError(f"decided at block {block}, chain is at {head}: not signing a stale decision")
        try:
            tx_hash = self.sender(tx)
        except Exception as e:
            self.guard.record_send(tenant, action_id, None, f"{type(e).__name__}: {str(e)[:150]}")
            raise
        self.guard.record_send(tenant, action_id, tx_hash)
        return tx_hash


def node_sender(rpc_url: str) -> TxSender:
    """A sender for a node that holds the account's key (anvil dev accounts in tests and demos). Not for production."""
    from qedra.adapters.evm_tx.rpc import JsonRpc  # noqa: PLC0415  (only needed by tests and demos)

    rpc = JsonRpc(rpc_url)

    def send(tx: ProposedTx) -> str:
        h = rpc.call("eth_sendTransaction", tx.rpc())
        if not isinstance(h, str):
            raise GuardSignerError("the node returned no transaction hash")
        return h

    return send
