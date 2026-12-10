"""Durable Guard state: decided actions (for windows, idempotency and approvals) and the audit log (spec 5.4).

SQLAlchemy Core over SQLite locally; the schema avoids SQLite-only features so Postgres works (M13). Every decision
runs in one write transaction (SQLite ``BEGIN IMMEDIATE``): the history read, the action row and the audit entry
commit together or not at all, and two concurrent decisions cannot both read the same history (which would let a
split payment slip past a limit).

The audit log is append-only and hash-chained: each entry's hash covers its sequence number, timestamp, kind,
payload and the previous entry's hash. ``verify_audit`` detects edited, deleted, inserted or reordered entries.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    Connection,
    Engine,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    event,
    insert,
    select,
    update,
)
from sqlalchemy.pool import StaticPool

from qedra.core.models.action import canonical_json

GENESIS = "0" * 64

metadata = MetaData()

actions = Table(
    "guard_actions",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("id", String(64), nullable=False, unique=True),
    Column("tenant", String(128), nullable=False),
    Column("actor", String(256), nullable=False),
    Column("tool", String(256), nullable=False),
    Column("target_kind", String(8), nullable=False),
    Column("t_us", BigInteger, nullable=False),  # window time: decision time, or approval time once released
    Column("status", String(16), nullable=False),
    Column("dedup_key", String(1024), nullable=True, unique=True),
    Column("args_hash", String(64), nullable=False),
    Column("record", Text, nullable=False),  # encoded Rec (incl. stored conversions)
    Column("user", Text, nullable=True),  # UserFacts JSON of the principal (re-used when re-deciding)
    Column("required_roles", Text, nullable=False, default="[]"),
    Column("approved_roles", Text, nullable=False, default="[]"),
    Column("approvers", Text, nullable=False, default="[]"),
    Column("expires_us", BigInteger, nullable=True),
    Column("policy_version", String(64), nullable=False),
    Column("decision", Text, nullable=False),  # latest Decision JSON
    Index("ix_guard_actions_window", "tenant", "tool", "status", "t_us"),
)

audit = Table(
    "guard_audit",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=False),
    Column("at_us", BigInteger, nullable=False),
    Column("tenant", String(128), nullable=False),
    Column("kind", String(32), nullable=False),
    Column("payload", Text, nullable=False),
    Column("prev_hash", String(64), nullable=False),
    Column("hash", String(64), nullable=False),
)


class Status(StrEnum):
    ALLOWED = "allowed"
    HELD = "held"
    DENIED = "denied"
    EXPIRED = "expired"
    REJECTED = "rejected"


COUNTED = (Status.ALLOWED.value, Status.HELD.value)  # spec 5.2: allowed and held actions count in aggregates


def entry_hash(seq: int, at_us: int, tenant: str, kind: str, payload: str, prev_hash: str) -> str:  # noqa: PLR0917
    body = canonical_json(
        {"seq": seq, "at_us": at_us, "tenant": tenant, "kind": kind, "payload": payload, "prev": prev_hash}
    )
    return hashlib.sha256(body.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class AuditProblem:
    seq: int
    problem: str


def make_engine(url: str = "sqlite:///:memory:") -> Engine:
    """An engine whose transactions are serialized. In-memory SQLite shares one connection across threads."""
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite") and ":memory:" in url:
        kwargs = {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
    eng = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(eng, "connect")
        def _connect(dbapi_conn: Any, _rec: Any) -> None:
            dbapi_conn.isolation_level = None  # SQLAlchemy docs recipe: we emit BEGIN ourselves
            cur = dbapi_conn.cursor()
            if ":memory:" not in url:
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA synchronous=FULL")  # a decision is durable once returned
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

        @event.listens_for(eng, "begin")
        def _begin(conn: Connection) -> None:
            conn.exec_driver_sql("BEGIN IMMEDIATE")

    metadata.create_all(eng)
    return eng


class Store:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @contextmanager
    def tx(self) -> Iterator[Connection]:
        with self.engine.begin() as conn:
            yield conn

    # ---- actions ----------------------------------------------------------------------------------------------

    @staticmethod
    def by_dedup(conn: Connection, key: str) -> dict[str, Any] | None:
        row = conn.execute(select(actions).where(actions.c.dedup_key == key)).mappings().first()
        return dict(row) if row else None

    @staticmethod
    def by_id(conn: Connection, action_id: str) -> dict[str, Any] | None:
        row = conn.execute(select(actions).where(actions.c.id == action_id)).mappings().first()
        return dict(row) if row else None

    @staticmethod
    def history(
        conn: Connection, tenant: str, tool: str, since_us: int, exclude_id: str | None = None
    ) -> list[tuple[str, int, str]]:
        """(id, t_us, record JSON) of counted actions with t_us > since_us, in decision order."""
        q = (
            select(actions.c.id, actions.c.t_us, actions.c.record)
            .where(
                actions.c.tenant == tenant,
                actions.c.tool == tool,
                actions.c.status.in_(COUNTED),
                actions.c.t_us > since_us,
            )
            .order_by(actions.c.seq)
        )
        return [(r.id, r.t_us, r.record) for r in conn.execute(q) if r.id != exclude_id]

    @staticmethod
    def insert_action(conn: Connection, **values: Any) -> None:
        conn.execute(insert(actions).values(**values))

    @staticmethod
    def update_action(conn: Connection, action_id: str, **values: Any) -> None:
        conn.execute(update(actions).where(actions.c.id == action_id).values(**values))

    @staticmethod
    def held(conn: Connection, tenant: str) -> list[dict[str, Any]]:
        q = select(actions).where(actions.c.tenant == tenant, actions.c.status == Status.HELD.value)
        return [dict(r) for r in conn.execute(q.order_by(actions.c.seq)).mappings()]

    @staticmethod
    def purge(conn: Connection, before_us: int) -> int:
        """Drop finished actions decided before ``before_us`` (idempotency keys go with them). Held ones stay."""
        res = conn.execute(delete(actions).where(actions.c.t_us < before_us, actions.c.status != Status.HELD.value))
        return int(res.rowcount or 0)

    # ---- audit ------------------------------------------------------------------------------------------------

    @staticmethod
    def append_audit(conn: Connection, tenant: str, at_us: int, kind: str, payload: dict[str, Any]) -> str:
        last = conn.execute(select(audit.c.seq, audit.c.hash).order_by(audit.c.seq.desc()).limit(1)).first()
        seq, prev = (1, GENESIS) if last is None else (last.seq + 1, last.hash)
        body = canonical_json(payload)
        h = entry_hash(seq, at_us, tenant, kind, body, prev)
        conn.execute(
            insert(audit).values(seq=seq, at_us=at_us, tenant=tenant, kind=kind, payload=body, prev_hash=prev, hash=h)
        )
        return h

    def audit_entries(self) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(audit).order_by(audit.c.seq)).mappings()
            return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def verify_audit(self, anchor: str | None = None) -> list[AuditProblem]:
        """Recompute the chain. ``anchor``: a head hash exported earlier; the chain must still contain it, which
        detects truncation (deleting the newest entries leaves a valid but shorter chain)."""
        problems: list[AuditProblem] = []
        prev = GENESIS
        expected_seq = 1
        seen = {GENESIS}
        with self.engine.connect() as conn:
            for r in conn.execute(select(audit).order_by(audit.c.seq)):
                if r.seq != expected_seq:
                    problems.append(AuditProblem(r.seq, f"sequence gap: expected {expected_seq}"))
                if r.prev_hash != prev:
                    problems.append(AuditProblem(r.seq, "previous-hash link broken"))
                if entry_hash(r.seq, r.at_us, r.tenant, r.kind, r.payload, r.prev_hash) != r.hash:
                    problems.append(AuditProblem(r.seq, "entry content does not match its hash"))
                prev = r.hash
                seen.add(r.hash)
                expected_seq = r.seq + 1
        if anchor is not None and anchor not in seen:
            problems.append(AuditProblem(expected_seq, "the exported anchor is no longer in the chain (truncated?)"))
        return problems

    def head(self) -> str:
        with self.engine.connect() as conn:
            last = conn.execute(select(audit.c.hash).order_by(audit.c.seq.desc()).limit(1)).first()
            return GENESIS if last is None else str(last.hash)
