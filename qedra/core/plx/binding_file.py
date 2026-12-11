"""Bindings as JSON files, for policies whose fields do not come from a tool schema (chain policies) and for CI.

Format::

    {"target_kind": "chain", "target": "anvil",
     "fields": {"amount": {"kind": "money", "assets": ["USDC"], "required": false}, "token": {"kind": "str"}},
     "accounts": {"treasury": "USDC"}}
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind, FieldSpec


class _Field(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: FieldKind
    required: bool = True
    pii: bool = False
    assets: list[str] = []
    currency_field: str | None = None
    amount_format: AmountFormat = AmountFormat.MINOR
    minimum: int | None = None


class _BindingFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_kind: TargetKind
    target: str
    fields: dict[str, _Field]
    accounts: dict[str, str] = {}


def load_binding(path: Path) -> Binding:
    return binding_from_dict(json.loads(path.read_text()))


def binding_from_dict(doc: Any) -> Binding:
    raw = _BindingFile.model_validate(doc)
    fields = {n: FieldSpec(f.kind, f.required, f.pii, frozenset(f.assets), f.currency_field, f.amount_format, f.minimum)
              for n, f in raw.fields.items()}  # fmt: skip
    return Binding(raw.target_kind, raw.target, fields, accounts=dict(raw.accounts))


def dump_binding(b: Binding) -> str:
    doc: dict[str, Any] = {
        "target_kind": b.target_kind.value,
        "target": b.target,
        "fields": {
            n: {"kind": f.kind.value, "required": f.required, "pii": f.pii, "assets": sorted(f.assets),
                "currency_field": f.currency_field, "amount_format": f.amount_format.value, "minimum": f.minimum}
            for n, f in b.fields.items()
        },
        "accounts": dict(b.accounts),
    }  # fmt: skip
    return json.dumps(doc, indent=2) + "\n"
