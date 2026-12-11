"""Turn an ``Action`` into the typed record PLX evaluates, checking it against the tool's binding.

Anything that does not match the binding (a missing required field, a string where money is expected, a currency
outside the money field's assets, an amount finer than the minor unit, a float anywhere) is a schema violation: the
engine denies the call. Nothing is coerced.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, NamedTuple

from qedra.core.models.action import Action, ChainTxTarget, JsonValue, ToolTarget, canonical_json
from qedra.core.models.money import InexactAmountError, Money, MoneyError, asset
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import AmountFormat, Binding, FieldKind


class SchemaViolationError(ValueError):
    """The call does not match its tool's binding; the engine denies it (fail closed)."""


class M(NamedTuple):
    """Money inside the evaluator: integer minor units and an asset code (fast, exact, hashable)."""

    minor: int
    cur: str


def to_us(t: datetime) -> int:
    """Timezone-aware datetime -> integer microseconds since the epoch (exact; no float)."""
    if t.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    d = t.astimezone(UTC) - datetime(1970, 1, 1, tzinfo=UTC)
    return (d.days * 86_400 + d.seconds) * 1_000_000 + d.microseconds


def target_of(action: Action) -> tuple[TargetKind, str]:
    t = action.target
    if isinstance(t, ToolTarget):
        return TargetKind.TOOL, t.tool
    if isinstance(t, ChainTxTarget):
        return TargetKind.CHAIN, _CHAIN_NAMES.get(t.chain_id, str(t.chain_id))
    raise SchemaViolationError(f"Guard does not decide {action.kind} actions")


_CHAIN_NAMES = {
    1: "ethereum",
    10: "optimism",
    137: "polygon",
    8453: "base",
    42161: "arbitrum",
    11155111: "sepolia",
    31337: "anvil",
}


@dataclass(frozen=True, slots=True)
class Rec:
    """One action as PLX sees it. ``conv`` holds the conversions stored at decision time (never re-priced)."""

    id: str
    t_us: int
    actor: str
    tool: str
    fields: dict[str, Any]  # M, str, int, bool
    conv: dict[str, dict[str, M]] = field(default_factory=dict)  # money field -> asset -> converted amount
    tx: dict[str, Any] = field(default_factory=dict)  # chain actions: to, from, value (M in ETH)


def _money(name: str, raw: JsonValue, cur: str, fmt: AmountFormat) -> M:
    a = asset(cur)
    if isinstance(raw, bool) or not isinstance(raw, int | str | Decimal):
        raise SchemaViolationError(f"{name}: expected an amount, got {type(raw).__name__}")
    if fmt is AmountFormat.MINOR:
        if not isinstance(raw, int):
            raise SchemaViolationError(f"{name}: expected an integer number of minor units, got {raw!r}")
        return M(raw, a.code)
    try:
        return M(Money.of(raw, a).minor, a.code)
    except InexactAmountError:
        raise SchemaViolationError(f"{name}: {raw!r} is finer than the minor unit of {a.code}") from None
    except MoneyError as e:
        raise SchemaViolationError(f"{name}: {e}") from None


def normalize(action: Action, binding: Binding, decided_at: datetime) -> Rec:  # noqa: PLR0912
    kind, target = target_of(action)
    if (kind, target) != (binding.target_kind, binding.target):
        raise SchemaViolationError(f"binding is for {binding.target}, action targets {target}")
    args = action.arguments
    extra = set(args) - set(binding.fields)
    if extra:
        raise SchemaViolationError(f"unexpected argument(s) {sorted(extra)}")
    out: dict[str, Any] = {}
    for name, spec in binding.fields.items():
        if name not in args or args[name] is None:
            if spec.required:
                raise SchemaViolationError(f"missing required argument {name!r}")
            continue
        raw = args[name]
        if spec.kind is FieldKind.STR:
            if not isinstance(raw, str):
                raise SchemaViolationError(f"{name}: expected a string")
            out[name] = raw
        elif spec.kind is FieldKind.BOOL:
            if not isinstance(raw, bool):
                raise SchemaViolationError(f"{name}: expected a boolean")
            out[name] = raw
        elif spec.kind is FieldKind.INT:
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise SchemaViolationError(f"{name}: expected an integer")
            out[name] = raw
        elif spec.kind is FieldKind.JSON:
            if not isinstance(raw, (dict, list)):
                raise SchemaViolationError(f"{name}: expected an object or array")
            out[name] = canonical_json(raw)
    for name, spec in binding.fields.items():
        if spec.kind is not FieldKind.MONEY or name not in args or args[name] is None:
            continue
        if spec.currency_field is not None:
            cur = out[spec.currency_field]
        else:
            (cur,) = spec.assets
        if cur not in spec.assets:
            raise SchemaViolationError(f"{name}: currency {cur!r} is not one of {sorted(spec.assets)}")
        out[name] = _money(name, args[name], cur, spec.amount_format)
    for name, spec in binding.fields.items():
        v = out.get(name)
        if spec.minimum is not None and v is not None:
            n = v.minor if isinstance(v, M) else v
            if n < spec.minimum:
                raise SchemaViolationError(f"{name}: {n} is below the minimum {spec.minimum}")
    tx: dict[str, Any] = {}
    if isinstance(action.target, ChainTxTarget):
        tx = {"to": action.target.to or "", "from": action.target.from_, "value": M(action.target.value_wei, "ETH")}
    return Rec(action.id, to_us(decided_at), action.actor.id, target, out, tx=tx)


def encode_rec(r: Rec) -> dict[str, Any]:
    def enc(v: Any) -> Any:
        return {"$m": [v.minor, v.cur]} if isinstance(v, M) else v

    return {
        "id": r.id,
        "t_us": r.t_us,
        "actor": r.actor,
        "tool": r.tool,
        "fields": {k: enc(v) for k, v in r.fields.items()},
        "conv": {f: {c: [m.minor, m.cur] for c, m in cs.items()} for f, cs in r.conv.items()},
        "tx": {k: enc(v) for k, v in r.tx.items()},
    }


def decode_rec(d: dict[str, Any], t_us: int | None = None) -> Rec:
    def dec(v: Any) -> Any:
        return M(int(v["$m"][0]), str(v["$m"][1])) if isinstance(v, dict) else v

    return Rec(
        id=d["id"],
        t_us=d["t_us"] if t_us is None else t_us,
        actor=d["actor"],
        tool=d["tool"],
        fields={k: dec(v) for k, v in d["fields"].items()},
        conv={f: {c: M(int(m[0]), str(m[1])) for c, m in cs.items()} for f, cs in d["conv"].items()},
        tx={k: dec(v) for k, v in d.get("tx", {}).items()},
    )


def mask(value: str) -> str:
    """Account numbers and other personal identifiers in logs: keep the last four characters (rule 10)."""
    return "****" + value[-4:] if len(value) > 4 else "****"


def masked_fields(r: Rec, binding: Binding) -> dict[str, JsonValue]:
    out: dict[str, JsonValue] = {}
    for k, v in r.fields.items():
        spec = binding.fields.get(k)
        if isinstance(v, M):
            a = asset(v.cur)
            out[k] = str(Money(minor=v.minor, asset=a))
        elif spec is not None and spec.pii and isinstance(v, str):
            out[k] = mask(v)
        else:
            out[k] = v
    return out
