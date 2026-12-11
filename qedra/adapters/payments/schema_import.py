"""Tool-schema import (spec 8.1): MCP tool definitions and OpenAPI operations become typed PLX field bindings.

A JSON Schema says ``integer`` or ``string``; it never says "this is money in kobo". Which fields are money, in which
assets and units, is therefore stated explicitly, either inside the schema (an ``x-qedra`` keyword on the property)
or in an *overlay* the policy owner keeps next to the policy (the overlay wins). The importer never guesses money:
a guess that turned an amount into a plain integer would silently drop every currency check. It does suggest likely
money fields, for a human to confirm.

Mapping (D-104):

- ``string`` (with or without ``enum``) -> ``str``; ``integer`` -> ``int`` (``minimum`` kept); ``boolean`` -> ``bool``
- ``object`` / ``array`` -> ``json``: accepted and audit-logged, never usable in rules (bind the part you need)
- ``number`` -> refused unless the overlay makes it money or an integer: JSON numbers with a fraction are floats,
  which QEDRA never accepts for amounts (rule 5)
- a property marked money -> ``money`` with its assets, ``minor``/``major`` format and optional currency field
- PII: fields marked ``pii`` plus every field whose name looks personal (account numbers, phone, e-mail, names, BVN,
  NIN, addresses) are masked in logs. Masking more is the safe direction, so this heuristic is applied, and reported.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from qedra.core.models.money import asset
from qedra.core.plx.ast import TargetKind
from qedra.core.plx.binding import RESERVED_FIELDS, AmountFormat, Binding, FieldKind, FieldSpec

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PII = re.compile(
    r"(account(_?(number|no|num))?$|iban|bvn|nin$|ssn|phone|msisdn|mobile|e_?mail|(first|last|full|middle)_?name"
    r"|^name$|holder|address|dob|date_?of_?birth|passport|card|pan$|cvv)",
    re.IGNORECASE,
)
_MONEY_HINT = re.compile(r"(amount|amt|value|price|total|fee|sum|balance)", re.IGNORECASE)


class SchemaImportError(ValueError):
    """The schema cannot be bound without a human decision; the message says which field and why."""


@dataclass(frozen=True)
class MoneyOverlay:
    assets: tuple[str, ...]
    format: AmountFormat = AmountFormat.MINOR
    currency_field: str | None = None


@dataclass(frozen=True)
class FieldOverlay:
    money: MoneyOverlay | None = None
    pii: bool | None = None
    kind: FieldKind | None = None  # e.g. force an integer-valued ``number`` to ``int``


@dataclass(frozen=True)
class ToolOverlay:
    fields: Mapping[str, FieldOverlay] = field(default_factory=dict)
    idempotency_field: str | None = None  # the argument carrying the provider's idempotency key, if any


@dataclass
class ImportReport:
    tool: str
    binding: Binding
    pii_auto: list[str] = field(default_factory=list)  # masked by the name heuristic
    json_fields: list[str] = field(default_factory=list)  # usable in no rule
    money_suggestions: list[str] = field(default_factory=list)  # look like money but are not bound as money
    idempotency_field: str | None = None
    warnings: list[str] = field(default_factory=list)


def parse_overlay(doc: Mapping[str, Any]) -> dict[str, ToolOverlay]:
    """``{tool: {"idempotency_field": str, "fields": {name: {"money": {...}, "pii": bool, "kind": str}}}}``."""
    out: dict[str, ToolOverlay] = {}
    for tool, spec in doc.items():
        unknown = set(spec) - {"fields", "idempotency_field"}
        if unknown:
            raise SchemaImportError(f"overlay for {tool}: unknown keys {sorted(unknown)}")
        fields = {name: _field_overlay(f"{tool}.{name}", fo) for name, fo in (spec.get("fields") or {}).items()}
        out[tool] = ToolOverlay(fields, spec.get("idempotency_field"))
    return out


def _field_overlay(where: str, fo: Mapping[str, Any]) -> FieldOverlay:
    unknown = set(fo) - {"money", "pii", "kind"}
    if unknown:
        raise SchemaImportError(f"{where}: unknown overlay keys {sorted(unknown)}")
    money = None
    if fo.get("money") is not None:
        m = fo["money"]
        assets = m.get("assets")
        if not assets or not isinstance(assets, list) or not all(isinstance(a, str) for a in assets):
            raise SchemaImportError(f"{where}: money needs a non-empty list of asset codes")
        try:
            fmt = AmountFormat(m.get("format", "minor"))
        except ValueError as e:
            raise SchemaImportError(f"{where}: money format must be 'minor' or 'major'") from e
        money = MoneyOverlay(tuple(assets), fmt, m.get("currency_field"))
    kind = None
    if fo.get("kind") is not None:
        try:
            kind = FieldKind(fo["kind"])
        except ValueError as e:
            raise SchemaImportError(f"{where}: unknown kind {fo['kind']!r}") from e
        if kind is FieldKind.MONEY:
            raise SchemaImportError(f"{where}: declare money with the 'money' key, not kind")
    pii = fo.get("pii")
    if pii is not None and not isinstance(pii, bool):
        raise SchemaImportError(f"{where}: pii must be true or false")
    return FieldOverlay(money, pii, kind)


def _merged(prop: Mapping[str, Any], over: FieldOverlay | None, where: str) -> FieldOverlay:
    """Schema ``x-qedra`` keyword, then the overlay on top."""
    inline = _field_overlay(where, prop["x-qedra"]) if isinstance(prop.get("x-qedra"), Mapping) else FieldOverlay()
    if over is None:
        return inline
    return FieldOverlay(
        over.money if over.money is not None else inline.money,
        over.pii if over.pii is not None else inline.pii,
        over.kind if over.kind is not None else inline.kind,
    )


def _schema_type(prop: Mapping[str, Any], where: str) -> str:
    t = prop.get("type")
    if isinstance(t, list):  # ["string", "null"]: nullable, the non-null type decides
        non_null = [x for x in t if x != "null"]
        if len(non_null) != 1:
            raise SchemaImportError(f"{where}: union types {t} are not supported; bind the field in the overlay")
        t = non_null[0]
    if t is None:
        if "enum" in prop and all(isinstance(x, str) for x in prop["enum"]):
            return "string"
        if "properties" in prop:
            return "object"
        if any(k in prop for k in ("anyOf", "oneOf", "allOf", "$ref")):
            raise SchemaImportError(f"{where}: anyOf/oneOf/allOf/$ref are not supported here; resolve them first")
        raise SchemaImportError(f"{where}: the schema gives no type")
    if not isinstance(t, str):
        raise SchemaImportError(f"{where}: invalid type {t!r}")
    return t


def bind_object_schema(  # noqa: PLR0912, PLR0915 - one pass over the properties, each case explicit
    tool: str, schema: Mapping[str, Any], overlay: ToolOverlay | None = None
) -> ImportReport:
    """Bind a JSON Schema object (an MCP ``inputSchema`` or an OpenAPI JSON request body) for tool ``tool``."""
    if schema.get("type", "object") != "object":
        raise SchemaImportError(f"{tool}: input schema must be an object, got {schema.get('type')!r}")
    props: Mapping[str, Any] = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    ov = overlay or ToolOverlay()
    missing = (set(ov.fields) | ({ov.idempotency_field} if ov.idempotency_field else set())) - set(props)
    if missing:
        raise SchemaImportError(f"{tool}: overlay names fields the schema does not have: {sorted(missing)}")
    report_pii: list[str] = []
    json_fields: list[str] = []
    suggestions: list[str] = []
    specs: dict[str, FieldSpec] = {}
    for name, prop in props.items():
        where = f"{tool}.{name}"
        if not _IDENT.match(name):
            raise SchemaImportError(f"{where}: not a valid PLX field name")
        if name in RESERVED_FIELDS:
            raise SchemaImportError(f"{where}: {name!r} is reserved by the engine; rename it in the overlay layer")
        fo = _merged(prop, ov.fields.get(name), where)
        t = _schema_type(prop, where)
        req = name in required
        auto_pii = bool(_PII.search(name))
        pii = fo.pii if fo.pii is not None else auto_pii
        if pii and fo.pii is None:
            report_pii.append(name)
        if fo.money is not None:
            if t not in {"integer", "string", "number"}:
                raise SchemaImportError(f"{where}: a money field must be an integer, string or number, not {t}")
            if t == "string" and fo.money.format is AmountFormat.MINOR:
                raise SchemaImportError(f"{where}: a string amount must use the 'major' format (decimal string)")
            minimum = prop.get("minimum") if fo.money.format is AmountFormat.MINOR else None
            try:
                for code in fo.money.assets:
                    asset(code)
                specs[name] = FieldSpec(FieldKind.MONEY, required=req, pii=pii, assets=frozenset(fo.money.assets),
                                        currency_field=fo.money.currency_field, amount_format=fo.money.format,
                                        minimum=minimum if isinstance(minimum, int) else None)  # fmt: skip
            except (KeyError, ValueError) as e:
                raise SchemaImportError(f"{where}: {e.args[0] if e.args else e}") from e
            continue
        kind = fo.kind
        if kind is None:
            if t == "string":
                kind = FieldKind.STR
            elif t == "integer":
                kind = FieldKind.INT
            elif t == "boolean":
                kind = FieldKind.BOOL
            elif t in {"object", "array"}:
                kind = FieldKind.JSON
            elif t == "number":
                raise SchemaImportError(
                    f"{where}: 'number' fields may carry fractions (floats are never accepted, rule 5); declare it "
                    "money (with assets and format) or kind 'int' in the overlay"
                )
            else:
                raise SchemaImportError(f"{where}: unsupported type {t!r}")
        if kind is FieldKind.JSON:
            json_fields.append(name)
        if kind in {FieldKind.INT, FieldKind.STR} and _MONEY_HINT.search(name):
            suggestions.append(name)
        minimum = prop.get("minimum") if kind is FieldKind.INT else None
        specs[name] = FieldSpec(kind, required=req, pii=pii, minimum=minimum if isinstance(minimum, int) else None)
    try:
        binding = Binding(TargetKind.TOOL, tool, specs)
    except ValueError as e:
        raise SchemaImportError(f"{tool}: {e}") from e
    rep = ImportReport(tool, binding, sorted(report_pii), sorted(json_fields), sorted(suggestions),
                       ov.idempotency_field)  # fmt: skip
    if suggestions:
        rep.warnings.append(
            f"{', '.join(sorted(suggestions))}: name looks like money but the field is bound as a plain value; "
            "declare it money in the overlay if it is one"
        )
    if ov.idempotency_field is None:
        rep.warnings.append("no idempotency field: retries of this tool are distinct actions (coverage risk, 5.4)")
    return rep


def import_mcp_tools(tools: Any, overlay: Mapping[str, ToolOverlay] | None = None) -> list[ImportReport]:
    """MCP ``tools/list`` result (``{"tools": [...]}``) or a list of tool definitions."""
    items = tools.get("tools") if isinstance(tools, Mapping) else tools
    if not isinstance(items, list):
        raise SchemaImportError("expected a tools/list result or a list of MCP tool definitions")
    ov = overlay or {}
    out = []
    names = [t.get("name") for t in items]
    unknown = set(ov) - set(names)
    if unknown:
        raise SchemaImportError(f"overlay names tools that are not defined: {sorted(unknown)}")
    for t in items:
        name = t.get("name")
        if not isinstance(name, str) or not name:
            raise SchemaImportError("an MCP tool definition has no name")
        schema = t.get("inputSchema")
        if not isinstance(schema, Mapping):
            raise SchemaImportError(f"{name}: no inputSchema")
        out.append(bind_object_schema(name, schema, ov.get(name)))
    return out


_METHODS = ("post", "put", "patch", "delete", "get")


def import_openapi(doc: Mapping[str, Any], overlay: Mapping[str, ToolOverlay] | None = None) -> list[ImportReport]:
    """OpenAPI 3 operations with an ``operationId``: the JSON request body's properties plus path and query
    parameters become the tool's arguments. Local ``#/components/schemas`` references are resolved."""
    if not str(doc.get("openapi", "")).startswith("3."):
        raise SchemaImportError("only OpenAPI 3.x documents are supported")
    ov = overlay or {}
    out = []
    seen: set[str] = set()
    for path, item in (doc.get("paths") or {}).items():
        for method in _METHODS:
            op = item.get(method)
            if not isinstance(op, Mapping):
                continue
            op_id = op.get("operationId")
            if not isinstance(op_id, str):
                raise SchemaImportError(f"{method.upper()} {path}: an operation needs an operationId to be a tool")
            props: dict[str, Any] = {}
            required: list[str] = []
            for raw in [*(item.get("parameters") or []), *(op.get("parameters") or [])]:
                p = _resolve(doc, raw)
                if p.get("in") not in {"path", "query"}:
                    continue  # headers and cookies are transport, not the action's arguments
                props[p["name"]] = _resolve(doc, p.get("schema") or {})
                if p.get("required") or p.get("in") == "path":
                    required.append(p["name"])
            body = (((op.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema")
            if body is not None:
                body = _resolve(doc, body)
                for name, prop in (body.get("properties") or {}).items():
                    if name in props:
                        raise SchemaImportError(f"{op_id}: {name!r} is both a parameter and a body field")
                    props[name] = _resolve(doc, prop)
                required += list(body.get("required") or [])
            seen.add(op_id)
            out.append(bind_object_schema(op_id, {"type": "object", "properties": props, "required": required},
                                          ov.get(op_id)))  # fmt: skip
    unknown = set(ov) - seen
    if unknown:
        raise SchemaImportError(f"overlay names operations that are not defined: {sorted(unknown)}")
    return out


def _resolve(doc: Mapping[str, Any], node: Any, depth: int = 0) -> Any:
    if depth > 16:
        raise SchemaImportError("$ref chain too deep (cycle?)")
    if isinstance(node, Mapping) and "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise SchemaImportError(f"only local references are supported, got {ref!r}")
        cur: Any = doc
        for part in ref[2:].split("/"):
            if not isinstance(cur, Mapping) or part not in cur:
                raise SchemaImportError(f"unresolvable reference {ref}")
            cur = cur[part]
        return _resolve(doc, cur, depth + 1)
    return node
