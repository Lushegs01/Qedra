"""Durable Guard state: decided actions (for windows, idempotency and approvals) and the audit log (spec 5.4).

SQLAlchemy Core over SQLite locally, or Postgres (``postgresql+psycopg://``, the ``postgres`` extra). Every decision
runs in one write transaction that excludes every other writer (SQLite ``BEGIN IMMEDIATE``; on Postgres a
transaction-scoped advisory lock taken at BEGIN): the history read, the action row and the audit entry commit
together or not at all, and two concurrent decisions, even from separate Guard processes sharing the database,
cannot both read the same history (which would let a split payment slip past a limit).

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
    bindparam,
    create_engine,
    delete,
    event,
    func,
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
    # rev: bumped on every insert and update. Writers are serialized (BEGIN IMMEDIATE), so revs increase in commit
    # order and "rev > r" is exactly the set of rows changed since a reader last saw revision r (window cache).
    Column("rev", BigInteger, nullable=False),
    Index("ix_guard_actions_window", "tenant", "tool", "status", "t_us"),
    Index("ix_guard_actions_rev", "tenant", "tool", "rev"),
    Index("ix_guard_actions_rev_all", "rev"),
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

# Where the retained audit chain starts after older entries were exported and pruned (M13 retention). One row.
audit_checkpoint = Table(
    "guard_audit_checkpoint",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("seq", Integer, nullable=False),  # last pruned entry
    Column("hash", String(64), nullable=False),  # its hash: the first retained entry's prev_hash
    Column("pruned_at_us", BigInteger, nullable=False),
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


# Postgres advisory-lock key that serializes Guard writers (an arbitrary constant: "QEDRA" in ASCII).
PG_WRITER_LOCK = 0x5145445241


def make_engine(url: str = "sqlite:///:memory:") -> Engine:
    """An engine whose transactions are serialized. In-memory SQLite shares one connection across threads."""
    if url.startswith("postgres") and not url.startswith("postgresql+psycopg://"):
        raise ValueError("use a postgresql+psycopg:// URL (install the 'postgres' extra)")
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

    elif url.startswith("postgresql"):

        @event.listens_for(eng, "begin")
        def _pg_begin(conn: Connection) -> None:
            # held until COMMIT or ROLLBACK, like SQLite's write lock; READ COMMITTED then sees every earlier commit
            conn.exec_driver_sql(f"SELECT pg_advisory_xact_lock({PG_WRITER_LOCK})")

    metadata.create_all(eng)
    return eng


# Hot-path statements, built once (bound parameters only): SQLAlchemy then skips per-call construction work.
_BY_DEDUP = select(actions).where(actions.c.dedup_key == bindparam("key"))
_NEXT_REV = select(func.coalesce(func.max(actions.c.rev), 0))
_CHANGES = (
    select(actions.c.id, actions.c.t_us, actions.c.status, actions.c.record, actions.c.rev)
    .where(
        actions.c.tenant == bindparam("tenant"), actions.c.tool == bindparam("tool"), actions.c.rev > bindparam("rev")
    )
    .order_by(actions.c.rev)
)
_AUDIT_HEAD = select(audit.c.seq, audit.c.hash).order_by(audit.c.seq.desc()).limit(1)
_INSERT_ACTION = insert(actions)
_INSERT_AUDIT = insert(audit)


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
        row = conn.execute(_BY_DEDUP, {"key": key}).mappings().first()
        return dict(row) if row else None

    @staticmethod
    def release_dedup(conn: Connection, action_id: str) -> None:
        """Free an action's idempotency key so a new action may take it (on-chain nonce reuse, see the engine)."""
        conn.execute(update(actions).where(actions.c.id == action_id).values(dedup_key=None))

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
    def _next_rev(conn: Connection) -> int:
        return int(conn.execute(_NEXT_REV).scalar_one()) + 1

    @classmethod
    def insert_action(cls, conn: Connection, **values: Any) -> None:
        conn.execute(_INSERT_ACTION, {**values, "rev": cls._next_rev(conn)})

    @classmethod
    def update_action(cls, conn: Connection, action_id: str, **values: Any) -> None:
        conn.execute(update(actions).where(actions.c.id == action_id).values(**values, rev=cls._next_rev(conn)))

    @staticmethod
    def max_rev(conn: Connection, tenant: str, tool: str) -> int:
        q = select(func.coalesce(func.max(actions.c.rev), 0)).where(actions.c.tenant == tenant, actions.c.tool == tool)
        return int(conn.execute(q).scalar_one())

    @staticmethod
    def changes(conn: Connection, tenant: str, tool: str, after_rev: int) -> list[tuple[str, int, str, str, int]]:
        """(id, t_us, status, record JSON, rev) of every row of this tenant and tool changed after ``after_rev``."""
        rows = conn.execute(_CHANGES, {"tenant": tenant, "tool": tool, "rev": after_rev})
        return [(r.id, r.t_us, r.status, r.record, r.rev) for r in rows]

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
        last = conn.execute(_AUDIT_HEAD).first()
        if last is None:  # empty table: start after the retention checkpoint, if any
            cp = conn.execute(select(audit_checkpoint.c.seq, audit_checkpoint.c.hash)).first()
            seq, prev = (1, GENESIS) if cp is None else (cp.seq + 1, cp.hash)
        else:
            seq, prev = last.seq + 1, last.hash
        body = canonical_json(payload)
        h = entry_hash(seq, at_us, tenant, kind, body, prev)
        conn.execute(
            _INSERT_AUDIT, {"seq": seq, "at_us": at_us, "tenant": tenant, "kind": kind, "payload": body,
                            "prev_hash": prev, "hash": h},
        )  # fmt: skip
        return h

    def audit_entries(self) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(audit).order_by(audit.c.seq)).mappings()
            return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def audit_since(self, tenant: str, after_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        """Entries for ``tenant`` (and tenant-wide ``*`` entries such as policy activations) after ``after_seq``."""
        q = (select(audit).where(audit.c.seq > after_seq, audit.c.tenant.in_([tenant, "*"]))
             .order_by(audit.c.seq).limit(limit))  # fmt: skip
        with self.engine.connect() as conn:
            return [{**dict(r), "payload": json.loads(r["payload"])} for r in conn.execute(q).mappings()]

    def audit_start(self) -> tuple[int, str]:
        """(last pruned seq, its hash): where the retained chain starts; (0, GENESIS) if nothing was pruned."""
        with self.engine.connect() as conn:
            cp = conn.execute(select(audit_checkpoint).where(audit_checkpoint.c.id == 1)).first()
        return (0, GENESIS) if cp is None else (int(cp.seq), str(cp.hash))

    def verify_audit(self, anchor: str | None = None) -> list[AuditProblem]:
        """Recompute the chain. ``anchor``: a head hash exported earlier; the chain must still contain it, which
        detects truncation (deleting the newest entries leaves a valid but shorter chain). After retention pruning
        the chain is checked from the checkpoint (the last pruned entry, whose export holds the earlier part)."""
        problems: list[AuditProblem] = []
        start_seq, prev = self.audit_start()
        expected_seq = start_seq + 1
        seen = {prev}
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

    def audit_rows(self, *, through_seq: int | None = None) -> list[dict[str, Any]]:
        """Raw entries (payload as stored, so an export can be re-hashed), oldest first."""
        q = select(audit).order_by(audit.c.seq)
        if through_seq is not None:
            q = q.where(audit.c.seq <= through_seq)
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(q).mappings()]

    @staticmethod
    def prune_audit(conn: Connection, through_seq: int, now_us: int) -> int:
        """Delete entries up to ``through_seq`` and move the checkpoint there. The caller must have exported them."""
        row = conn.execute(select(audit.c.seq, audit.c.hash).where(audit.c.seq == through_seq)).first()
        if row is None:
            raise ValueError(f"no audit entry {through_seq}")
        n = int(conn.execute(delete(audit).where(audit.c.seq <= through_seq)).rowcount or 0)
        conn.execute(delete(audit_checkpoint))
        conn.execute(insert(audit_checkpoint).values(id=1, seq=row.seq, hash=row.hash, pruned_at_us=now_us))
        return n

    def head(self) -> str:
        with self.engine.connect() as conn:
            last = conn.execute(select(audit.c.hash).order_by(audit.c.seq.desc()).limit(1)).first()
        return self.audit_start()[1] if last is None else str(last.hash)
