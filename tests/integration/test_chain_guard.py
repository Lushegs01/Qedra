"""M8 gate: Guard for on-chain transactions against real anvil nodes (a "chain" and a fork node).

Fails, never skips, when anvil is missing (as the Docker tests do). Every fail-closed path of spec 7 is exercised:
reverts, simulation failures, fork drift, nonce mismatch, an invariant that cannot be evaluated, nonce collisions,
stale decisions and send failures. The demo itself runs with every LLM entry point replaced by a counter.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import socket
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from qedra.adapters.evm_tx.abi import Function
from qedra.adapters.evm_tx.decode import ChainCaller, ProposedTx
from qedra.adapters.evm_tx.guard import ChainGuard
from qedra.adapters.evm_tx.rpc import JsonRpc
from qedra.adapters.evm_tx.signer import GuardedSigner, StaleDecisionError, TxBlockedError, node_sender
from qedra.adapters.evm_tx.simulate import AnvilProcess, ForkSimulator, Invariant
from qedra.adapters.payments.guard import Verdict
from qedra.core.llm import client as llm_client
from qedra.core.llm import providers as llm_providers
from qedra.core.models.context import UserFacts
from qedra.core.models.verdict import SystemReason
from qedra.core.runtime.engine import ApprovalRefusedError

ROOT = Path(__file__).resolve().parents[2]
ANVIL = shutil.which("anvil") or "/opt/foundry/bin/anvil"
E6 = 10**6


def _load_demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location("treasury_demo", ROOT / "examples" / "treasury-agent" / "demo.py")
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["treasury_demo"] = mod
    spec.loader.exec_module(mod)
    return mod


demo = _load_demo()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def nodes() -> Iterator[dict[str, Any]]:
    assert Path(ANVIL).exists(), "Foundry's anvil is required for the on-chain Guard tests"
    with AnvilProcess(_free_port(), anvil=ANVIL, chain_id=demo.CHAIN_ID) as chain_node:
        chain = demo.Chain(chain_node.url)
        addrs = demo.deploy(chain)
        with AnvilProcess(_free_port(), anvil=ANVIL, fork_url=chain_node.url) as fork_node:
            yield {"chain": chain, "chain_url": chain_node.url, "fork_url": fork_node.url, "addrs": addrs}


@pytest.fixture
def guard(nodes: dict[str, Any]) -> ChainGuard:
    g: ChainGuard = demo.build_guard(nodes["chain_url"], nodes["fork_url"], nodes["addrs"])
    return g


CALLER = ChainCaller(tenant="acme", agent_id="treasury-bot")
SWAP = demo.SWAP


def _propose(nodes: dict[str, Any], to: str, data: str, nonce: int | None = None) -> ProposedTx:
    n = nodes["chain"].rpc.nonce(demo.AGENT) if nonce is None else nonce
    return ProposedTx.model_validate({"chain_id": demo.CHAIN_ID, "from": demo.AGENT, "to": to, "data": data,
                                      "nonce": n})  # fmt: skip


def _swap(nodes: dict[str, Any], amount: int, min_out: int = 0, pool: str = "deep_pool", **kw: Any) -> ProposedTx:
    a = nodes["addrs"]
    return _propose(nodes, a["treasury"], SWAP.encode(a[pool], a["usdc"], amount, min_out), **kw)


# ---- the demo, LLM-free ------------------------------------------------------------------------------------------


def test_treasury_demo_every_expectation_holds_with_zero_llm_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def counter(name: str) -> Any:
        def f(*_: Any, **__: Any) -> Any:
            calls.append(name)
            raise AssertionError(f"LLM invoked on the Guard decision path: {name}")

        return f

    for cls in (llm_providers.AnthropicProvider, llm_providers.OpenAICompatibleProvider):
        for meth in ("__init__", "complete", "count_prompt_tokens"):
            monkeypatch.setattr(cls, meth, counter(f"{cls.__name__}.{meth}"))
    monkeypatch.setattr(llm_client.LLMClient, "__init__", counter("LLMClient.__init__"))
    monkeypatch.setattr(llm_client, "client_from_env", counter("client_from_env"))

    r = demo.run(anvil=ANVIL, base_port=_free_port(), latency_samples=10, quiet=True)
    assert r["unsafe"] == "BLOCKED"
    assert r["unsafe_reason"] == "breaks solvency"
    assert "solvency: true -> FALSE" in r["unsafe_trace"]
    assert "usdc: treasury -> thin_pool  90000000000" in r["unsafe_trace"]
    assert r["nonce_after_unsafe"] == 0  # nothing was signed
    assert r["safe"] == "SIGNED"
    assert r["solvent_after_safe"] is True
    assert r["retry_hash"] == r["safe_hash"]
    assert r["nonce_after_retry"] == 1  # the retry was not re-sent
    assert r["approval"] == "HELD"
    assert r["approval_released"] is True
    assert r["audit_problems"] == 0
    assert r["sim_latency_ms"]["n"] == 10
    assert calls == []  # allowed, denied and held decisions: zero LLM invocations


# ---- decisions ---------------------------------------------------------------------------------------------------


def test_a_reverting_transaction_is_denied_with_its_reason_and_never_signed(
    nodes: dict[str, Any], guard: ChainGuard
) -> None:
    before = nodes["chain"].rpc.nonce(demo.AGENT)
    signer = GuardedSigner(guard, node_sender(nodes["chain_url"]), CALLER)
    with pytest.raises(TxBlockedError) as e:
        signer.send_transaction(_swap(nodes, 1_000 * E6, min_out=10_000 * E6))  # impossible minimum: reverts
    chk = e.value.result.check
    assert chk.decision.system_reason is SystemReason.SIMULATION_REVERTED
    assert chk.reason == "slippage"
    assert "REVERTED: slippage" in e.value.trace
    assert nodes["chain"].rpc.nonce(demo.AGENT) == before


def test_the_drain_rule_reads_the_simulated_balance_change(nodes: dict[str, Any], guard: ChainGuard) -> None:
    a = nodes["addrs"]
    pay = demo.PAY.encode(a["usdc"], "0x" + "33" * 20, 150_000 * E6)
    r = guard.check(_propose(nodes, a["treasury"], pay), CALLER)
    assert r.verdict is Verdict.DENY
    assert r.simulation is not None
    assert r.simulation.balance_changes["treasury"].minor == -150_000 * E6
    assert 1 in {f.rule_index for f in r.check.decision.fired}  # "treasury drain" (rule 1) fired


def test_an_invariant_that_cannot_be_evaluated_holds_never_allows(nodes: dict[str, Any]) -> None:
    g = demo.build_guard(nodes["chain_url"], nodes["fork_url"], nodes["addrs"])
    eoa = "0x" + "44" * 20  # no code: the view call returns no data
    g.simulator.invariants = (Invariant("solvency", eoa, "isSolvent()"),)
    r = g.check(_swap(nodes, 1_000 * E6), CALLER)
    assert r.verdict is Verdict.HOLD
    assert r.simulation is not None
    assert "solvency" in r.simulation.invariant_errors
    assert "NOT EVALUATED" in r.trace


def test_simulator_unreachable_fails_closed(nodes: dict[str, Any]) -> None:
    g = demo.build_guard(nodes["chain_url"], f"http://127.0.0.1:{_free_port()}", nodes["addrs"])
    r = g.check(_swap(nodes, 1_000 * E6), CALLER)
    assert r.verdict is Verdict.DENY
    assert r.check.decision.system_reason is SystemReason.SIMULATION_FAILED


def test_wrong_nonce_fails_closed(nodes: dict[str, Any], guard: ChainGuard) -> None:
    n = nodes["chain"].rpc.nonce(demo.AGENT)
    r = guard.check(_swap(nodes, 1_000 * E6, nonce=n + 5), CALLER)
    assert r.verdict is Verdict.DENY
    assert r.check.decision.system_reason is SystemReason.SIMULATION_FAILED
    assert "nonce" in (r.check.reason or "")


class _OtherUpstream(JsonRpc):
    """A fork node whose resets fork a different chain than the one Guard reads (simulates drift or a reorg)."""

    def __init__(self, url: str, other: str) -> None:
        super().__init__(url)
        self.other = other

    def call(self, method: str, *params: Any) -> Any:
        if method == "anvil_reset":
            params = ({"forking": {**params[0]["forking"], "jsonRpcUrl": self.other}},)
        return super().call(method, *params)


def test_fork_drift_is_detected(nodes: dict[str, Any]) -> None:
    with AnvilProcess(_free_port(), anvil=ANVIL, chain_id=demo.CHAIN_ID) as other:
        o = JsonRpc(other.url)
        while o.block_number() < nodes["chain"].rpc.block_number():
            o.call("evm_mine")
        g = demo.build_guard(nodes["chain_url"], nodes["fork_url"], nodes["addrs"])
        g.simulator = ForkSimulator(_OtherUpstream(nodes["fork_url"], other.url), JsonRpc(nodes["chain_url"]),
                                    g.simulator.invariants, g.simulator.watches)  # fmt: skip
        r = g.check(_swap(nodes, 1_000 * E6), CALLER)
    assert r.verdict is Verdict.DENY
    assert "fork drift" in (r.check.reason or "")


# ---- nonces, approvals and signing ---------------------------------------------------------------------------------


def test_a_different_transaction_for_a_signed_nonce_is_a_collision(nodes: dict[str, Any], guard: ChainGuard) -> None:
    signer = GuardedSigner(guard, node_sender(nodes["chain_url"]), CALLER)
    first = _swap(nodes, 1_000 * E6)
    signer.send_transaction(first)
    other = _swap(nodes, 2_000 * E6, nonce=first.nonce)
    r = guard.check(other, CALLER)
    assert r.verdict is Verdict.DENY
    assert r.check.decision.system_reason is SystemReason.IDEMPOTENCY_COLLISION
    assert r.simulation is None  # decided from the record, not re-simulated


def test_a_denied_nonce_is_free_for_the_next_proposal(nodes: dict[str, Any], guard: ChainGuard) -> None:
    bad = _swap(nodes, 90_000 * E6, pool="thin_pool")
    assert guard.check(bad, CALLER).verdict is Verdict.DENY
    assert guard.check(bad, CALLER).simulation is None  # an identical retry gets the original DENY
    good = _swap(nodes, 1_000 * E6, nonce=bad.nonce)
    assert guard.check(good, CALLER).verdict is Verdict.ALLOW
    assert "nonce_reused" in [e["kind"] for e in guard.engine.store.audit_entries()]


def test_a_stale_allow_is_not_signed(nodes: dict[str, Any], guard: ChainGuard) -> None:
    sent: list[ProposedTx] = []

    def record(tx: ProposedTx) -> str:
        sent.append(tx)
        return "0x" + "00" * 32

    signer = GuardedSigner(guard, record, CALLER, max_block_lag=0)
    r = guard.check(_swap(nodes, 1_000 * E6), CALLER)
    assert r.verdict is Verdict.ALLOW
    nodes["chain"].rpc.call("evm_mine")
    with pytest.raises(StaleDecisionError):
        signer.send_approved(r.action_id)
    assert sent == []
    _, block, h = guard.claim("acme", r.action_id)  # returned to "allowed", not lost: it can still be claimed
    assert h is None
    assert r.simulation is not None
    assert block == r.simulation.block


def test_a_failed_send_is_recorded_and_never_retried_automatically(nodes: dict[str, Any], guard: ChainGuard) -> None:
    def broken(_: ProposedTx) -> str:
        raise ConnectionError("wallet offline")

    signer = GuardedSigner(guard, broken, CALLER)
    tx = _swap(nodes, 1_000 * E6)
    with pytest.raises(ConnectionError):
        signer.send_transaction(tx)
    with pytest.raises(ApprovalRefusedError, match="send_failed"):
        signer.send_transaction(tx)  # the retry gets the ALLOW, but the claim refuses: it may have been broadcast


def test_approval_rechecks_and_refuses_a_now_reverting_transaction(nodes: dict[str, Any], guard: ChainGuard) -> None:
    a = nodes["addrs"]
    tx = _propose(nodes, a["usdc"], demo.APPROVE.encode(a["thin_pool"], 5 * E6))
    r = guard.check(tx, CALLER)
    assert r.verdict is Verdict.HOLD
    assert r.check.required_roles == frozenset({"cfo"})
    bot_as_cfo = UserFacts(id="treasury-bot", roles=frozenset({"cfo"}))
    with pytest.raises(ApprovalRefusedError):
        guard.approve("acme", r.action_id, bot_as_cfo, CALLER)  # maker-checker: the proposer cannot approve
    nodes["chain"].rpc.call("eth_sendTransaction", {"from": demo.AGENT, "to": a["treasury"], "data": "0x",
                                                   "nonce": hex(tx.nonce)})  # fmt: skip  # nonce now used elsewhere
    with pytest.raises(ApprovalRefusedError, match="re-check"):
        guard.approve("acme", r.action_id, UserFacts(id="cfo-1", roles=frozenset({"cfo"})), CALLER)


def test_invariant_view_with_arguments_is_refused() -> None:
    with pytest.raises(ValueError, match="no arguments"):
        Invariant("x", "0x" + "11" * 20, "isSolvent(uint256)")
    assert Function.parse("isSolvent()").selector.startswith("0x")


def test_committed_demo_bytecode_matches_a_fresh_sandboxed_compile() -> None:
    """The demo deploys examples/treasury-agent/build/contracts.json; it must be exactly what the source compiles to."""
    from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE  # noqa: PLC0415
    from qedra.sandbox.docker import SandboxSpec, run, stage_source  # noqa: PLC0415

    src = stage_source(ROOT / "examples" / "treasury-agent" / "contracts")
    res = run(
        SandboxSpec(
            image=ANALYSER_IMAGE,
            entrypoint="/opt/solc/solc-0.8.39",
            command=("--optimize", "--metadata-hash", "none", "--combined-json", "abi,bin", "Treasury.sol"),
            source_dir=src,
            timeout_s=120,
        )
    )
    assert res.exit_code == 0, res.stderr[-2000:]
    fresh = json.loads(res.stdout)["contracts"]
    committed = demo.BUILD["contracts"]
    assert {k.split(":")[1]: "0x" + v["bin"] for k, v in fresh.items()} == {k: v["bin"] for k, v in committed.items()}
