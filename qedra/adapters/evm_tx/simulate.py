"""Fork simulation of a proposed transaction (spec 7.2).

One long-lived anvil process is the fork node. For every check it is reset to fork the upstream chain at a pinned
block (``anvil_reset``), so each simulation starts from exactly that block's state and nothing leaks between
checks. The simulation then:

1. confirms the fork really is at the pinned block (its block hash equals upstream's: catches reorgs and a fork
   that silently followed the chain, LIMIT F-5), the chain id matches, and the transaction's nonce is the sender's
   next nonce at that block;
2. reads the watched balances and the registered invariants on the pre-state;
3. sends the transaction from the impersonated sender (nothing is signed; the fork is never broadcast);
4. reads the receipt, a call trace (``debug_traceTransaction`` with the call tracer), the token Transfer events,
   the revert reason, then the watched balances and invariants on the post-state.

Any failure of steps 1-4 raises ``SimulationError``: Guard turns that into a fail-closed decision. An invariant whose
view call reverts is reported as not evaluated (the rule reading it becomes UNKNOWN → hold), never as true.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qedra.adapters.evm_tx.abi import (
    ERC20_BALANCE_OF,
    TRANSFER_TOPIC,
    AbiError,
    Function,
    address,
    revert_reason,
)
from qedra.adapters.evm_tx.decode import ProposedTx
from qedra.adapters.evm_tx.rpc import JsonRpc, RpcError, hex_int
from qedra.core.models.money import Money, asset

DEFAULT_GAS_CAP = 10_000_000


class SimulationError(RuntimeError):
    """The transaction could not be simulated faithfully. Never treated as a pass."""


@dataclass(frozen=True)
class Invariant:
    """A protocol invariant registered for post-state checks: a view function returning ``bool``."""

    name: str
    contract: str
    signature: str  # e.g. "isSolvent()"

    def __post_init__(self) -> None:
        object.__setattr__(self, "contract", address(self.contract))
        fn = Function.parse(self.signature, ("bool",))
        if fn.inputs:
            raise ValueError("an invariant takes no arguments")


@dataclass(frozen=True)
class Watch:
    """A watched account balance, read before and after: ``balance_change(<name>)`` in PLX."""

    name: str
    account: str
    asset: str  # QEDRA asset code; "ETH" with token None means the native balance
    token: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "account", address(self.account))
        if self.token is not None:
            object.__setattr__(self, "token", address(self.token))
        elif self.asset != "ETH":
            raise ValueError("a token balance needs the token address")
        asset(self.asset)


@dataclass(frozen=True)
class TokenTransfer:
    token: str
    sender: str
    recipient: str
    amount: int


@dataclass(frozen=True)
class Simulation:
    block: int
    block_hash: str
    tx_hash: str
    success: bool
    revert_reason: str | None
    gas_used: int
    balance_changes: dict[str, Money]
    invariants_pre: dict[str, bool]
    invariants_post: dict[str, bool]
    invariant_errors: dict[str, str]
    transfers: tuple[TokenTransfer, ...]
    trace: dict[str, Any] | None
    latency_ms: float
    notes: tuple[str, ...] = ()


@dataclass
class ForkSimulator:
    fork: JsonRpc
    upstream: JsonRpc
    invariants: tuple[Invariant, ...] = ()
    watches: tuple[Watch, ...] = ()
    gas_cap: int = DEFAULT_GAS_CAP
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def head(self) -> int:
        return self.upstream.block_number()

    def simulate(self, tx: ProposedTx, block: int | None = None) -> Simulation:
        """Simulate ``tx`` on top of upstream block ``block`` (default: the current head)."""
        with self._lock:
            t0 = time.perf_counter()
            try:
                return self._simulate(tx, block, t0)
            except RpcError as e:
                raise SimulationError(f"node error: {e}") from e
            except AbiError as e:
                raise SimulationError(f"undecodable node answer: {e}") from e

    def _simulate(self, tx: ProposedTx, block: int | None, t0: float) -> Simulation:
        n = self.head() if block is None else block
        up = self.upstream.block(n)
        if self.upstream.chain_id() != tx.chain_id:
            raise SimulationError("the transaction is for a different chain than the upstream node")
        self.fork.call("anvil_reset", {"forking": {"jsonRpcUrl": self.upstream.url, "blockNumber": n}})
        forked = self.fork.block(n)
        if forked.get("hash") != up.get("hash"):
            raise SimulationError(f"fork drift: block {n} hash differs between fork and upstream")
        if self.fork.block_number() != n:
            raise SimulationError("fork is not at the pinned block")
        expected = self.fork.nonce(tx.from_)
        if tx.nonce != expected:
            raise SimulationError(f"nonce {tx.nonce} is not the sender's next nonce ({expected}) at block {n}")
        pre_bal = {w.name: self._balance(w) for w in self.watches}
        inv_pre, _ = self._invariants()

        # LIMIT F-13: after anvil_reset, automine leaves the transaction pending. Mine exactly one block explicitly,
        # so the simulated block holds this transaction and nothing else.
        self.fork.call("evm_setAutomine", False)
        self.fork.call("anvil_impersonateAccount", tx.from_)
        try:
            req = tx.rpc()
            req.pop("chainId", None)
            gas_limit = hex_int(up.get("gasLimit", hex(self.gas_cap)))
            req.setdefault("gas", hex(min(self.gas_cap, gas_limit)))
            tx_hash = self.fork.call("eth_sendTransaction", req)
        finally:
            self.fork.call("anvil_stopImpersonatingAccount", tx.from_)
        if not isinstance(tx_hash, str):
            raise SimulationError("the fork returned no transaction hash")
        self.fork.call("evm_mine")
        receipt = self.fork.call("eth_getTransactionReceipt", tx_hash)
        if not isinstance(receipt, dict) or hex_int(receipt.get("blockNumber")) != n + 1:
            raise SimulationError("the fork did not mine the transaction in the next block")
        success = hex_int(receipt.get("status")) == 1
        notes: list[str] = []
        trace: dict[str, Any] | None
        try:
            t = self.fork.call("debug_traceTransaction", tx_hash, {"tracer": "callTracer"})
            trace = t if isinstance(t, dict) else None
        except RpcError as e:
            trace = None
            notes.append(f"call trace unavailable: {e}")
        reason = None
        if not success:
            reason = revert_reason((trace or {}).get("output"))
        post_bal = {w.name: self._balance(w) for w in self.watches}
        inv_post, inv_err = self._invariants()
        changes = {w.name: Money(minor=post_bal[w.name] - pre_bal[w.name], asset=asset(w.asset)) for w in self.watches}
        return Simulation(
            block=n,
            block_hash=str(up.get("hash")),
            tx_hash=tx_hash,
            success=success,
            revert_reason=reason,
            gas_used=hex_int(receipt.get("gasUsed", "0x0")),
            balance_changes=changes,
            invariants_pre=inv_pre,
            invariants_post=inv_post,
            invariant_errors=inv_err,
            transfers=_transfers(receipt),
            trace=trace,
            latency_ms=(time.perf_counter() - t0) * 1000,
            notes=tuple(notes),
        )

    def _balance(self, w: Watch) -> int:
        if w.token is None:
            return self.fork.eth_balance(w.account)
        out = self.fork.eth_call(w.token, ERC20_BALANCE_OF.encode(w.account))
        (v,) = ERC20_BALANCE_OF.decode_output(out)
        if not isinstance(v, int):
            raise SimulationError("balanceOf did not return an integer")
        return v

    def _invariants(self) -> tuple[dict[str, bool], dict[str, str]]:
        ok: dict[str, bool] = {}
        err: dict[str, str] = {}
        for inv in self.invariants:
            fn = Function.parse(inv.signature, ("bool",))
            try:
                (v,) = fn.decode_output(self.fork.eth_call(inv.contract, fn.encode()))
            except (RpcError, AbiError) as e:
                err[inv.name] = revert_reason(e.data) if isinstance(e, RpcError) and e.data else str(e)
                continue
            ok[inv.name] = bool(v)
        return ok, err


def _transfers(receipt: Mapping[str, Any]) -> tuple[TokenTransfer, ...]:
    out: list[TokenTransfer] = []
    for log in receipt.get("logs") or ():
        topics = log.get("topics") or []
        if len(topics) == 3 and topics[0] == TRANSFER_TOPIC and isinstance(log.get("data"), str):
            try:
                amount = int(log["data"], 16)
            except ValueError:
                continue
            out.append(TokenTransfer(address(log["address"]), "0x" + topics[1][-40:], "0x" + topics[2][-40:], amount))
    return tuple(out)


# ---- the fork node -------------------------------------------------------------------------------------------------


@dataclass
class AnvilProcess:
    """A local anvil, started and stopped by QEDRA. ``fork_url`` makes it a fork node (reset per check)."""

    port: int
    anvil: str = "anvil"
    fork_url: str | None = None
    chain_id: int | None = None
    extra: tuple[str, ...] = ()
    proc: subprocess.Popen[bytes] | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout_s: float = 30.0) -> AnvilProcess:
        cmd = [self.anvil, "--host", "127.0.0.1", "--port", str(self.port), "--silent", *self.extra]
        if self.fork_url:
            cmd += ["--fork-url", self.fork_url, "--no-storage-caching"]
        if self.chain_id is not None:
            cmd += ["--chain-id", str(self.chain_id)]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd=Path.cwd())  # noqa: S603
        rpc = JsonRpc(self.url, timeout_s=2)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                err = self.proc.stderr.read().decode(errors="replace")[-500:] if self.proc.stderr else ""
                raise SimulationError(f"anvil exited at start: {err}")
            try:
                rpc.block_number()
                return self
            except RpcError:
                time.sleep(0.1)
        self.stop()
        raise SimulationError("anvil did not answer in time")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def __enter__(self) -> AnvilProcess:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
