"""Treasury-agent demo (spec 12.3): Guard for an agent that moves a stablecoin treasury on-chain.

Two local anvil nodes, both started here, nothing leaves this machine:

* the "chain": stands in for the real network. The demo contracts are deployed on it, and the agent's signed
  transactions land on it;
* the "fork node": Guard resets it to fork the chain at the current block before every check and simulates the
  proposed transaction there. It is never broadcast.

The agent (``treasury-bot``) proposes, in order:

1. an UNSAFE swap: 90,000 USDC through a thin, lopsided pool. Simulation shows the treasury would end below its
   liabilities, so the solvency rule blocks it and the trace is printed. Nothing is signed;
2. a SAFE swap: 50,000 USDC through the deep pool. Solvent afterwards: Guard allows, the wallet signs, it lands;
3. the same safe swap again (a retry): Guard returns the original decision and hash, and nothing is re-sent;
4. a USDC approval to a contract that is not an allowed counterparty: held for the CFO. After the CFO approves,
   Guard re-simulates at the new head and only then signs.

Run: ``uv run python examples/treasury-agent/demo.py`` (needs Foundry's ``anvil`` on PATH or ``--anvil``).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from qedra.adapters.evm_tx.abi import Function, address
from qedra.adapters.evm_tx.decode import ChainCaller, Decoder, ProposedTx, Token
from qedra.adapters.evm_tx.guard import ChainGuard, static_chain_context
from qedra.adapters.evm_tx.rpc import JsonRpc
from qedra.adapters.evm_tx.signer import GuardedSigner, TxBlockedError, TxHeldError, node_sender
from qedra.adapters.evm_tx.simulate import AnvilProcess, ForkSimulator, Invariant, Watch
from qedra.core.models.context import UserFacts
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.store import Store, make_engine

HERE = Path(__file__).resolve().parent
BUILD = json.loads((HERE / "build" / "contracts.json").read_text())

# anvil's well-known development accounts (public test keys; never use them anywhere else)
DEPLOYER = "0xf39fd6e51aad88f6f4ce6ab8827279cfffb92266"
AGENT = "0x70997970c51812dc3a010c7d01b50e0d17dc79c8"
CHAIN_ID = 31337
E6 = 10**6

TREASURY_USDC = 1_000_000 * E6
LIABILITIES = 960_000 * E6
DEEP_POOL = (5_000_000 * E6, 5_000_000 * E6)
THIN_POOL = (200_000 * E6, 50_000 * E6)

SWAP = Function.parse("swap(address,address,uint256,uint256)")
PAY = Function.parse("pay(address,address,uint256)")
POOL_SWAP = Function.parse("swap(address,uint256,uint256,address)", ("uint256",))
APPROVE = Function.parse("approve(address,uint256)", ("bool",))
MINT = Function.parse("mint(address,uint256)")
TRANSFER = Function.parse("transfer(address,uint256)", ("bool",))
SYNC = Function.parse("sync()")


def _ctor_args(*words: object) -> str:
    out = ""
    for w in words:
        out += address(w)[2:].rjust(64, "0") if isinstance(w, str) else f"{w:064x}"
    return out


def _abi_string(s: str) -> str:
    b = s.encode()
    return f"{len(b):064x}" + b.hex().ljust(((len(b) + 31) // 32) * 64, "0")


class Chain:
    """The stand-in network, driven through its JSON-RPC (dev accounts are unlocked on anvil)."""

    def __init__(self, url: str) -> None:
        self.rpc = JsonRpc(url)

    def send(self, frm: str, to: str | None, data: str) -> dict[str, Any]:
        tx: dict[str, Any] = {"from": frm, "data": data, "gas": hex(5_000_000)}
        if to:
            tx["to"] = to
        h = self.rpc.call("eth_sendTransaction", tx)
        r = self.rpc.wait_receipt(h)
        if int(r["status"], 16) != 1:
            raise RuntimeError(f"setup transaction failed: {r}")
        return r

    def deploy(self, name: str, ctor: str = "") -> str:
        r = self.send(DEPLOYER, None, BUILD["contracts"][name]["bin"] + ctor)
        return address(r["contractAddress"])


def deploy(chain: Chain) -> dict[str, str]:
    """Two stablecoins, a deep pool, a thin lopsided pool and the treasury (operator = the agent)."""

    # DemoStable(string,string): dynamic args -> head offsets then tails
    def stable(name: str, sym: str) -> str:
        n, s = _abi_string(name), _abi_string(sym)
        return chain.deploy("DemoStable", f"{64:064x}{64 + len(n) // 2:064x}{n}{s}")

    usdc = stable("Demo USD Coin", "USDC")
    usdt = stable("Demo Tether", "USDT")
    deep = chain.deploy("StablePool", _ctor_args(usdc, usdt))
    thin = chain.deploy("StablePool", _ctor_args(usdc, usdt))
    treasury = chain.deploy("Treasury", _ctor_args(usdc, usdt, AGENT, LIABILITIES))
    for pool, (a, b) in ((deep, DEEP_POOL), (thin, THIN_POOL)):
        chain.send(DEPLOYER, usdc, MINT.encode(pool, a))
        chain.send(DEPLOYER, usdt, MINT.encode(pool, b))
        chain.send(DEPLOYER, pool, SYNC.encode())
    chain.send(DEPLOYER, usdc, MINT.encode(treasury, TREASURY_USDC))
    return {"usdc": usdc, "usdt": usdt, "deep_pool": deep, "thin_pool": thin, "treasury": treasury}


def build_guard(chain_url: str, fork_url: str, addrs: dict[str, str], db_url: str = "sqlite://") -> ChainGuard:
    decoder = Decoder(
        tokens=(Token(addrs["usdc"], "USDC"), Token(addrs["usdt"], "USDT")),
        functions={
            addrs["treasury"]: (SWAP, PAY),
            addrs["deep_pool"]: (POOL_SWAP,),
            addrs["thin_pool"]: (POOL_SWAP,),
        },
    )
    sim = ForkSimulator(
        fork=JsonRpc(fork_url),
        upstream=JsonRpc(chain_url),
        invariants=(Invariant("solvency", addrs["treasury"], "isSolvent()"),),
        watches=(Watch("treasury", addrs["treasury"], "USDC", addrs["usdc"]),),
    )
    engine = GuardEngine(Store(make_engine(db_url)))
    binding = decoder.binding("anvil", {"treasury": "USDC"})
    engine.activate(check(parse_one((HERE / "treasury.plx").read_text()), binding), datetime.now(UTC))
    labels = {v: k for k, v in addrs.items()} | {AGENT: "treasury-bot"}
    return ChainGuard(engine, sim, decoder, static_chain_context({"counterparties": frozenset({addrs["treasury"]})}),
                      labels=labels)  # fmt: skip


def run(  # noqa: PLR0915 (a linear, narrated script)
    anvil: str = "anvil", base_port: int = 18645, latency_samples: int = 0, quiet: bool = False
) -> dict[str, Any]:
    say = (lambda *_: None) if quiet else print
    results: dict[str, Any] = {}
    with AnvilProcess(base_port, anvil=anvil, chain_id=CHAIN_ID) as chain_node:
        chain = Chain(chain_node.url)
        addrs = deploy(chain)
        with AnvilProcess(base_port + 1, anvil=anvil, fork_url=chain_node.url) as fork_node:
            guard = build_guard(chain_node.url, fork_node.url, addrs)
            caller = ChainCaller(tenant="acme", agent_id="treasury-bot")
            signer = GuardedSigner(guard, node_sender(chain_node.url), caller)
            usdc, treasury = addrs["usdc"], addrs["treasury"]

            def propose(to: str, data: str) -> ProposedTx:
                return ProposedTx.model_validate({"chain_id": CHAIN_ID, "from": AGENT, "to": to, "data": data,
                                                  "nonce": chain.rpc.nonce(AGENT)})  # fmt: skip

            say("\n== 1. unsafe swap: 90,000 USDC through the thin pool, no slippage limit ==")
            unsafe = propose(treasury, SWAP.encode(addrs["thin_pool"], usdc, 90_000 * E6, 0))
            try:
                signer.send_transaction(unsafe)
                results["unsafe"] = "SIGNED"
            except TxBlockedError as e:
                results["unsafe"] = "BLOCKED"
                results["unsafe_reason"] = e.result.check.reason
                results["unsafe_trace"] = e.trace
                say(f"BLOCKED: {e.result.check.reason}\n{e.trace}")
            results["nonce_after_unsafe"] = chain.rpc.nonce(AGENT)

            say("\n== 2. safe swap: 50,000 USDC through the deep pool, min 49,000 USDT out ==")
            safe = propose(treasury, SWAP.encode(addrs["deep_pool"], usdc, 50_000 * E6, 49_000 * E6))
            h = signer.send_transaction(safe)
            receipt = chain.rpc.wait_receipt(h)
            results["safe"] = "SIGNED" if int(receipt["status"], 16) == 1 else "FAILED"
            results["safe_hash"] = h
            solvent = Function.parse("isSolvent()", ("bool",))
            results["solvent_after_safe"] = solvent.decode_output(chain.rpc.eth_call(treasury, solvent.encode()))[0]
            say(f"SIGNED and mined: {h}; treasury solvent on chain: {results['solvent_after_safe']}")

            say("\n== 3. the agent retries the same safe swap ==")
            results["retry_hash"] = signer.send_transaction(safe)
            results["nonce_after_retry"] = chain.rpc.nonce(AGENT)
            same = results["retry_hash"] == h
            say(f"same hash returned, nothing re-sent: {same} (agent nonce {results['nonce_after_retry']})")

            say("\n== 4. USDC approval to a contract that is not an allowed counterparty ==")
            appr = propose(usdc, APPROVE.encode(addrs["thin_pool"], 10_000 * E6))
            try:
                signer.send_transaction(appr)
                results["approval"] = "SIGNED"
            except TxHeldError as e:
                results["approval"] = "HELD"
                say(f"HELD: {e}")
                cfo = UserFacts(id="cfo-1", roles=frozenset({"cfo"}))
                chk = guard.approve("acme", e.action_id, cfo, caller)
                at = chk.simulation.block if chk.simulation else None
                say(f"CFO approved; Guard re-simulated at block {at}: {chk.verdict}")
                h2 = signer.send_approved(e.action_id)
                r2 = chain.rpc.wait_receipt(h2)
                results["approval_released"] = int(r2["status"], 16) == 1
                say(f"signed after approval: {h2}")

            if latency_samples:
                lat = []
                probe = propose(treasury, SWAP.encode(addrs["deep_pool"], usdc, 1_000 * E6, 0))
                for _ in range(latency_samples):
                    lat.append(guard.simulator.simulate(probe).latency_ms)
                lat.sort()
                results["sim_latency_ms"] = {
                    "n": len(lat),
                    "p50": round(statistics.median(lat), 1),
                    "p99": round(lat[min(len(lat) - 1, int(0.99 * len(lat)))], 1),
                    "max": round(lat[-1], 1),
                }
                say(f"\nfork simulation latency over {len(lat)} checks: {results['sim_latency_ms']}")
            results["audit_problems"] = len(guard.engine.store.verify_audit())
    return results


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--anvil", default="anvil")
    p.add_argument("--port", type=int, default=18645)
    p.add_argument("--latency", type=int, default=0, help="also measure fork-simulation latency over N checks")
    a = p.parse_args()
    r = run(a.anvil, a.port, a.latency)
    ok = (
        r.get("unsafe") == "BLOCKED"
        and r.get("safe") == "SIGNED"
        and r.get("retry_hash") == r.get("safe_hash")
        and r.get("approval_released") is True
        and r.get("audit_problems") == 0
    )
    print("\nall expectations:", "ok" if ok else f"FAILED {r}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
