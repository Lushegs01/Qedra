"""External audit anchors (M13, SECURITY_REVIEW #21).

The audit log's hash chain detects an edited, reordered or deleted entry, but someone who can write to the
database can rewrite the whole chain consistently. An anchor is the chain's head (sequence number and hash)
copied, on a schedule, to a file the database user cannot write. A later check confirms that the database still
holds every anchored entry with the same hash: a rewrite changes those hashes, and a truncation removes the
entries, so either is reported.

The anchor file is JSON Lines, one anchor per line. Each line also carries the hash of the line before it, so an
edited, removed or reordered anchor is detected too (appending a forged anchor is not: protect the file itself,
see docs/DEPLOYMENT.md).

Anchors on entries that retention has since pruned cannot be checked against the database. The one at the
checkpoint (the last pruned entry) is checked against the checkpoint; earlier ones are reported as pruned and
are covered by the retention export, which names its own head.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from qedra.core.runtime.store import AuditProblem, Store, audit

ANCHOR_GENESIS = "0" * 64


@dataclass(frozen=True)
class Anchor:
    seq: int
    hash: str
    at: str  # ISO-8601 UTC, when the anchor was taken
    prev: str  # line hash of the anchor before it (ANCHOR_GENESIS for the first)
    line: str  # SHA-256 over the fields above

    @staticmethod
    def line_hash(seq: int, hash_: str, at: str, prev: str) -> str:
        body = json.dumps({"seq": seq, "hash": hash_, "at": at, "prev": prev}, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(body.encode()).hexdigest()

    def to_json(self) -> str:
        return json.dumps({"seq": self.seq, "hash": self.hash, "at": self.at, "prev": self.prev, "line": self.line},
                          sort_keys=True)  # fmt: skip


@dataclass(frozen=True)
class AnchorCheck:
    anchors: int
    checked: int  # anchors compared with the database or the checkpoint
    pruned: int  # anchors on entries retention removed (covered by the retention exports)
    problems: tuple[AuditProblem, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


class AnchorFileError(ValueError):
    """The anchor file cannot be read as anchors."""


def load_anchors(path: Path) -> list[Anchor]:
    if not path.exists():
        return []
    out: list[Anchor] = []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            d = json.loads(raw)
            out.append(Anchor(int(d["seq"]), str(d["hash"]), str(d["at"]), str(d["prev"]), str(d["line"])))
        except (ValueError, KeyError, TypeError) as e:
            raise AnchorFileError(f"line {n}: {e}") from e
    return out


def current_head(store: Store) -> tuple[int, str]:
    """(seq, hash) of the newest audit entry; the checkpoint if every entry was pruned; (0, GENESIS) if none."""
    with store.engine.connect() as conn:
        last = conn.execute(select(audit.c.seq, audit.c.hash).order_by(audit.c.seq.desc()).limit(1)).first()
    return store.audit_start() if last is None else (int(last.seq), str(last.hash))


def record_anchor(store: Store, path: Path, now: datetime) -> tuple[Anchor, bool]:
    """Append the current head to ``path``. Returns (anchor, written); nothing is written when the head has not
    moved since the last anchor. The file is created if missing; an existing file must check out first, so a
    tampered anchor file is never silently extended."""
    anchors = load_anchors(path)
    bad = _file_problems(anchors)
    if bad:
        raise AnchorFileError("; ".join(p.problem for p in bad))
    seq, h = current_head(store)
    if anchors and (anchors[-1].seq, anchors[-1].hash) == (seq, h):
        return anchors[-1], False
    prev = anchors[-1].line if anchors else ANCHOR_GENESIS
    at = now.isoformat(timespec="seconds")
    a = Anchor(seq, h, at, prev, Anchor.line_hash(seq, h, at, prev))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(a.to_json() + "\n")
        f.flush()
        os.fsync(f.fileno())
    return a, True


def _file_problems(anchors: list[Anchor]) -> list[AuditProblem]:
    problems: list[AuditProblem] = []
    prev, last_seq = ANCHOR_GENESIS, -1
    for a in anchors:
        if a.prev != prev:
            problems.append(AuditProblem(a.seq, "anchor file: link to the previous anchor broken (line removed?)"))
        if Anchor.line_hash(a.seq, a.hash, a.at, a.prev) != a.line:
            problems.append(AuditProblem(a.seq, "anchor file: anchor content does not match its line hash"))
        if a.seq < last_seq:
            problems.append(AuditProblem(a.seq, "anchor file: sequence numbers go backwards"))
        prev, last_seq = a.line, max(last_seq, a.seq)
    return problems


def check_anchors(store: Store, path: Path) -> AnchorCheck:
    """Every anchor must still be in the database with the same hash (or match the retention checkpoint)."""
    anchors = load_anchors(path)
    problems = _file_problems(anchors)
    start_seq, start_hash = store.audit_start()
    head_seq, _ = current_head(store)
    wanted = [a.seq for a in anchors if a.seq > start_seq]
    with store.engine.connect() as conn:
        stored = {int(r.seq): str(r.hash) for r in conn.execute(
            select(audit.c.seq, audit.c.hash).where(audit.c.seq.in_(wanted)))} if wanted else {}  # fmt: skip
    checked = pruned = 0
    for a in anchors:
        if a.seq == 0:
            checked += 1  # an anchor of the empty log: nothing to compare
        elif a.seq < start_seq:
            pruned += 1
        elif a.seq == start_seq:
            checked += 1
            if a.hash != start_hash:
                problems.append(AuditProblem(a.seq, "anchored entry does not match the retention checkpoint"))
        elif a.seq > head_seq or a.seq not in stored:
            checked += 1
            problems.append(AuditProblem(a.seq, "anchored entry is no longer in the database (truncated?)"))
        else:
            checked += 1
            if stored[a.seq] != a.hash:
                problems.append(AuditProblem(a.seq, "anchored entry's hash changed (the chain was rewritten?)"))
    return AnchorCheck(len(anchors), checked, pruned, tuple(problems))
