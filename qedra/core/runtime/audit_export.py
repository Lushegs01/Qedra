"""Audit-log export (CSV/JSON) that a third party can verify offline (M13, spec 8.5).

An export carries every column the hash covers, with each payload exactly as stored (canonical JSON), so
``entry_hash`` can be recomputed without QEDRA's database. A whole-chain export also names where it starts
(``start``: the sequence number and hash just before its first entry; ``0`` and the genesis hash for a chain
that was never pruned), so a verifier checks every link from there to ``head``.

A tenant-scoped export (what one tenant's approver may download) leaves other tenants' entries out, so its
links cannot be checked; each entry's own hash still is, and the export says which kind it is.
Payloads were masked when they were written (rule 10); exporting does not unmask anything.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import Any

from qedra.core.runtime.store import GENESIS, AuditProblem, Store, entry_hash

FORMAT = "qedra-audit-export/1"
COLUMNS = ("seq", "at_us", "tenant", "kind", "payload", "prev_hash", "hash")


@dataclass(frozen=True)
class Export:
    scope: str  # "chain", or "tenant:<id>"
    start_seq: int
    start_hash: str
    entries: list[dict[str, Any]]

    @property
    def head(self) -> str:
        return str(self.entries[-1]["hash"]) if self.entries else self.start_hash

    def to_json(self) -> str:
        doc = {"format": FORMAT, "scope": self.scope, "start": {"seq": self.start_seq, "hash": self.start_hash},
               "head": self.head, "count": len(self.entries), "entries": self.entries}  # fmt: skip
        return json.dumps(doc, indent=1, sort_keys=True) + "\n"

    def to_csv(self) -> str:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        for e in self.entries:
            w.writerow({c: e[c] for c in COLUMNS})
        return buf.getvalue()


def _row(r: dict[str, Any]) -> dict[str, Any]:
    return {"seq": int(r["seq"]), "at_us": int(r["at_us"]), "tenant": str(r["tenant"]), "kind": str(r["kind"]),
            "payload": str(r["payload"]), "prev_hash": str(r["prev_hash"]), "hash": str(r["hash"])}  # fmt: skip


def export_chain(store: Store, *, through_seq: int | None = None) -> Export:
    """The retained chain from the retention checkpoint (or genesis), optionally only up to ``through_seq``."""
    start_seq, start_hash = store.audit_start()
    return Export("chain", start_seq, start_hash, [_row(r) for r in store.audit_rows(through_seq=through_seq)])


def export_tenant(store: Store, tenant: str) -> Export:
    """One tenant's entries plus tenant-wide (``*``) ones. Links are not checkable in this kind of export."""
    rows = [_row(r) for r in store.audit_rows() if r["tenant"] in {tenant, "*"}]
    return Export(f"tenant:{tenant}", 0, GENESIS, rows)


def _entry_problems(e: dict[str, Any]) -> list[AuditProblem]:
    if entry_hash(e["seq"], e["at_us"], e["tenant"], e["kind"], e["payload"], e["prev_hash"]) != e["hash"]:
        return [AuditProblem(e["seq"], "entry content does not match its hash")]
    return []


def verify(exp: Export, *, expected_head: str | None = None) -> list[AuditProblem]:
    """Recompute every hash; for a chain export also every link from ``start``. ``expected_head``: a head hash
    obtained separately (for example from the live system) that the export must end at, which detects an export
    with its newest entries cut off."""
    problems: list[AuditProblem] = []
    chain = exp.scope == "chain"
    seq, prev = exp.start_seq, exp.start_hash
    for e in exp.entries:
        problems += _entry_problems(e)
        if chain:
            if e["seq"] != seq + 1:
                problems.append(AuditProblem(e["seq"], f"sequence gap: expected {seq + 1}"))
            if e["prev_hash"] != prev:
                problems.append(AuditProblem(e["seq"], "previous-hash link broken"))
        seq, prev = e["seq"], e["hash"]
    if expected_head is not None and exp.head != expected_head:
        problems.append(AuditProblem(seq + 1, "the export does not end at the expected head (truncated?)"))
    return problems


class ExportFormatError(ValueError):
    """The file is not a QEDRA audit export, or a field has the wrong type."""


def load(text: str, *, csv_start_seq: int | None = None, csv_start_hash: str | None = None) -> Export:
    """Parse a JSON or CSV export. A CSV file carries no ``start``; it is taken as genesis unless given, and a
    CSV whose first entry does not follow it fails verification rather than being trusted."""
    stripped = text.lstrip()
    try:
        if stripped.startswith("{"):
            doc = json.loads(text)
            if doc.get("format") != FORMAT:
                raise ExportFormatError(f"not a {FORMAT} document")
            entries = [_row(e) for e in doc["entries"]]
            return Export(str(doc["scope"]), int(doc["start"]["seq"]), str(doc["start"]["hash"]), entries)
        reader = csv.DictReader(io.StringIO(text))
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ExportFormatError(f"CSV header must be {','.join(COLUMNS)}")
        entries = [_row(r) for r in reader]
    except (KeyError, TypeError, ValueError) as e:
        if isinstance(e, ExportFormatError):
            raise
        raise ExportFormatError(f"malformed export: {type(e).__name__}: {e}") from e
    return Export("chain", csv_start_seq or 0, csv_start_hash or GENESIS, entries)
