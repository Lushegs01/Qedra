"""Field bindings: what a tool call (or chain transaction) carries, with types (spec 5.2 "typed fields from tool JSON
schemas and contract ABIs"). M7 generates bindings from MCP/OpenAPI schemas; M8 from ABIs. M3 defines them by hand.

A money field is always pinned to a set of assets. If the set has more than one asset, the currency comes from a named
string field of the same call (``currency_field``); the type checker then only allows comparing it with a fixed
currency behind a guard such as ``call.currency == "NGN" and ...``, or after ``convert``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from qedra.core.models.money import asset
from qedra.core.plx.ast import TargetKind

RESERVED_FIELDS = frozenset({"actor", "tool", "t"})  # provided by the engine for every action


class FieldKind(StrEnum):
    STR = "str"
    INT = "int"
    BOOL = "bool"
    MONEY = "money"
    JSON = "json"  # an object or array imported from a tool schema: accepted and audit-logged, never usable in rules


class AmountFormat(StrEnum):
    MINOR = "minor"  # an integer number of minor units (e.g. kobo), as many payout APIs take
    MAJOR = "major"  # an exact decimal string or integer in major units ("1500.00"); floats are always rejected


@dataclass(frozen=True, slots=True)
class FieldSpec:
    kind: FieldKind
    required: bool = True
    pii: bool = False  # masked in the audit log and in every log line (rule 10)
    assets: frozenset[str] = frozenset()  # money only
    currency_field: str | None = None  # money only, required when len(assets) > 1
    amount_format: AmountFormat = AmountFormat.MINOR  # money only
    minimum: int | None = None  # money (minor units) and int: smallest accepted value, e.g. a schema's minimum

    def __post_init__(self) -> None:
        if self.kind is FieldKind.MONEY:
            if not self.assets:
                raise ValueError("a money field needs at least one asset")
            for code in self.assets:
                asset(code)  # unknown asset codes fail here, not at decision time
            if len(self.assets) > 1 and self.currency_field is None:
                raise ValueError("a money field with several assets needs a currency_field")
        elif self.assets or self.currency_field is not None:
            raise ValueError("assets and currency_field apply to money fields only")
        if self.minimum is not None and self.kind not in {FieldKind.MONEY, FieldKind.INT}:
            raise ValueError("minimum applies to money and int fields only")


@dataclass(frozen=True, slots=True)
class Binding:
    target_kind: TargetKind
    target: str
    fields: Mapping[str, FieldSpec]
    accounts: Mapping[str, str] = field(default_factory=dict)  # chain: account name -> asset, for balance_change

    def __post_init__(self) -> None:
        clash = RESERVED_FIELDS & set(self.fields)
        if clash:
            raise ValueError(f"fields {sorted(clash)} are reserved")
        for name, spec in self.fields.items():
            if spec.currency_field is not None:
                cf = self.fields.get(spec.currency_field)
                if cf is None or cf.kind is not FieldKind.STR or not cf.required:
                    raise ValueError(f"{name}: currency_field {spec.currency_field!r} must be a required string field")
        for code in self.accounts.values():
            asset(code)

    def money_fields_for_currency(self, currency_field: str) -> list[str]:
        return [n for n, s in self.fields.items() if s.currency_field == currency_field]
