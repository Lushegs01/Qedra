"""Bridge from benchmark policy cases to the PLX product types: the binding a case's actions imply.

The benchmark (M2) wrote actions in a neutral form (``args.amount = {minor, cur}``); the product reads tool calls
through a ``Binding``. This module derives the binding a case needs, so the M3 runtime can be cross-checked against
``qedra.bench.policy_ref`` case by case without changing any frozen case file.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from qedra.bench.policy_cases import PolicyCase
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec


def case_actions(case: PolicyCase) -> Iterator[dict[str, Any]]:
    for e in case.expectations:
        yield from e.sequence
    for lh in case.loopholes:
        yield from lh.sequence
    for c in case.contradictions:
        yield from c.prior
        yield c.action


def binding_for(case: PolicyCase, tool: str, extra_assets: frozenset[str] = frozenset()) -> Binding:
    """Money field ``amount`` over every asset the case's actions use; ``to``/``currency`` strings; chain facts."""
    assets = set(extra_assets)
    chain_fields: set[str] = set()
    for a in case_actions(case):
        assets.add(a["args"]["amount"]["cur"])
        chain_fields |= set(a["args"]) & {"post_solvency", "balance_change"}
    if not assets:
        raise ValueError(f"{case.id}: no actions to derive a binding from")
    fields = {
        "amount": FieldSpec(
            FieldKind.MONEY, assets=frozenset(assets), currency_field="currency", amount_format=AmountFormat.MINOR
        ),
        "currency": FieldSpec(FieldKind.STR),
        "to": FieldSpec(FieldKind.STR, pii=True),
    }
    if tool.startswith("chain:"):
        (cur,) = assets if len(assets) == 1 else (sorted(assets)[0],)
        return Binding(TargetKind.CHAIN, tool.removeprefix("chain:"), fields, accounts={"treasury": cur})
    return Binding(TargetKind.TOOL, tool, fields)
