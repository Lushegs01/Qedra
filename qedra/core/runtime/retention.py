"""Retention settings for Guard's database (M13, spec 8.5).

* Actions: finished actions older than the configured period are dropped. The period can never be shorter
  than the longest active aggregate window + 24h (spec 5.4), because aggregates and idempotency keys need
  them; a shorter setting is raised to that floor, and the report says so. Held actions are never dropped.
* Audit log: entries older than the configured period are removed **only after** they were written to an
  export file, read back and verified. Pruning appends an ``audit_pruned`` entry (naming the export file and
  its SHA-256) and moves a checkpoint to the last pruned entry, so the retained chain still verifies from
  there and the export proves the part before it. With no audit period set, nothing is pruned.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from qedra.core.runtime.audit_export import export_chain, load, verify
from qedra.core.runtime.engine import GuardEngine
from qedra.core.runtime.record import to_us
from qedra.core.runtime.store import audit


class RetentionError(RuntimeError):
    """Pruning was refused; nothing was deleted from the audit log."""


@dataclass(frozen=True)
class RetentionReport:
    actions_removed: int
    action_retention: timedelta  # the period actually applied (after the floor)
    raised_to_floor: bool
    audit_removed: int
    export_file: Path | None
    export_sha256: str | None


def _write_durably(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def prune_audit(
    engine: GuardEngine, now: datetime, keep: timedelta, export_dir: Path
) -> tuple[int, Path | None, str | None]:
    store = engine.store
    cutoff = to_us(now - keep)
    with store.engine.connect() as conn:
        first_kept = conn.execute(select(func.min(audit.c.seq)).where(audit.c.at_us >= cutoff)).scalar()
        last = conn.execute(select(func.max(audit.c.seq))).scalar()
    if last is None:
        return 0, None, None
    through = (int(last) if first_kept is None else int(first_kept)) - 1
    start_seq, _ = store.audit_start()
    if through <= start_seq:
        return 0, None, None
    if store.verify_audit():
        raise RetentionError("the audit chain does not verify; refusing to prune a tampered log")
    exp = export_chain(store, through_seq=through)
    export_dir.mkdir(parents=True, exist_ok=True)
    path = export_dir / f"audit-{start_seq + 1:010d}-{through:010d}.json"
    if path.exists():
        raise RetentionError(f"{path} already exists; refusing to overwrite an earlier export")
    _write_durably(path, exp.to_json())
    data = path.read_bytes()
    back = load(data.decode("utf-8"))
    if verify(back, expected_head=exp.head) or len(back.entries) != through - start_seq:
        raise RetentionError(f"{path} did not verify after writing; nothing pruned")
    digest = hashlib.sha256(data).hexdigest()
    with engine.exclusive() as conn:
        row = conn.execute(select(audit.c.hash).where(audit.c.seq == through)).first()
        if row is None or row.hash != exp.head:
            raise RetentionError("the audit log changed while exporting; nothing pruned")
        store.append_audit(conn, "*", to_us(now), "audit_pruned", {
            "through_seq": through, "through_hash": exp.head, "export_file": path.name, "export_sha256": digest,
            "entries": len(exp.entries)})  # fmt: skip
        n = store.prune_audit(conn, through, to_us(now))
    return n, path, digest


def apply(
    engine: GuardEngine, now: datetime, *, actions_keep: timedelta | None, audit_keep: timedelta | None,
    export_dir: Path | None,
) -> RetentionReport:  # fmt: skip
    floor = engine.min_action_retention()
    applied = floor if actions_keep is None else max(floor, actions_keep)
    removed = engine.purge(now, applied)
    audit_n, path, digest = 0, None, None
    if audit_keep is not None:
        if export_dir is None:
            raise RetentionError("an audit retention period needs an export directory: entries are exported first")
        audit_n, path, digest = prune_audit(engine, now, audit_keep, export_dir)
    raised = actions_keep is not None and actions_keep < floor
    return RetentionReport(removed, applied, raised, audit_n, path, digest)
