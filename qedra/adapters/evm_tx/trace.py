"""Plain-text rendering of a simulation: what a BLOCK returns to the agent and what an approver reads (spec 7.4)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from qedra.adapters.evm_tx.abi import revert_reason
from qedra.adapters.evm_tx.simulate import Simulation
from qedra.core.models.money import Money

_MAX_DEPTH = 12


def render(sim: Simulation, names: Mapping[str, str] | None = None, labels: Mapping[str, str] | None = None) -> str:
    """``names``: selector -> function name; ``labels``: address -> readable name. Both optional."""
    names = names or {}
    labels = {k.lower(): v for k, v in (labels or {}).items()}

    def who(a: object) -> str:
        s = str(a).lower()
        return labels.get(s, s[:10] + "…" if len(s) > 12 else s)

    lines = [
        f"simulated on a fork of block {sim.block} ({sim.block_hash[:18]}…) in {sim.latency_ms:.0f} ms",
        f"result: {'success' if sim.success else 'REVERTED: ' + (sim.revert_reason or '')}, gas used {sim.gas_used}",
    ]
    if sim.trace is not None:
        lines.append("call trace:")
        _calls(sim.trace, 1, lines, names, who)
    if sim.transfers:
        lines.append("token transfers:")
        lines += [f"  {who(t.token)}: {who(t.sender)} -> {who(t.recipient)}  {t.amount}" for t in sim.transfers]
    if sim.balance_changes:
        lines.append("balance changes:")
        lines += [f"  {k}: {_money(v)}" for k, v in sorted(sim.balance_changes.items())]
    names_inv = sorted(set(sim.invariants_pre) | set(sim.invariants_post) | set(sim.invariant_errors))
    if names_inv:
        lines.append("invariants (before -> after):")
        for n in names_inv:
            after = (
                _tf(sim.invariants_post[n])
                if n in sim.invariants_post
                else f"NOT EVALUATED ({sim.invariant_errors[n]})"
            )
            lines.append(f"  {n}: {_tf(sim.invariants_pre.get(n))} -> {after}")
    lines += [f"note: {n}" for n in sim.notes]
    return "\n".join(lines)


def _calls(node: Mapping[str, Any], depth: int, out: list[str], names: Mapping[str, str], who: Any) -> None:
    if depth > _MAX_DEPTH:
        out.append("  " * depth + "…")
        return
    data = str(node.get("input") or "0x")
    fn = names.get(data[:10], data[:10] if len(data) >= 10 else "(no data)")
    value = int(str(node.get("value") or "0x0"), 16)
    status = ""
    if node.get("error"):
        status = f"  !! {node.get('error')}"
        if node.get("output"):
            status += f": {revert_reason(node.get('output'))}"
    v = f" value={value}" if value else ""
    out.append(
        f"{'  ' * depth}{node.get('type', 'CALL')} {who(node.get('from'))} -> {who(node.get('to'))} {fn}{v}{status}"
    )
    for child in node.get("calls") or ():
        if isinstance(child, Mapping):
            _calls(child, depth + 1, out, names, who)


def _tf(v: bool | None) -> str:
    return "n/a" if v is None else ("true" if v else "FALSE")


def _money(m: Money) -> str:
    return f"{'+' if m.minor > 0 else ''}{m.to_decimal()} {m.asset.code}"
