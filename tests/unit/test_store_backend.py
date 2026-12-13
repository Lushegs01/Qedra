"""Which database the store tests ran on, so a Postgres CI run cannot silently fall back to SQLite (M13)."""

from __future__ import annotations

import os

from sqlalchemy import text

from qedra.core.runtime.store import PG_WRITER_LOCK, Store, make_engine


def test_store_backend_matches_the_requested_database() -> None:
    eng = Store(make_engine("sqlite:///:memory:")).engine
    want = "postgresql" if os.environ.get("QEDRA_TEST_DATABASE_URL") else "sqlite"
    assert eng.dialect.name == want


def test_postgres_writers_hold_the_advisory_lock_inside_a_transaction() -> None:
    store = Store(make_engine("sqlite:///:memory:"))
    if store.engine.dialect.name != "postgresql":
        return  # SQLite serializes writers with BEGIN IMMEDIATE (covered by the concurrency tests)
    q = (
        "SELECT count(*) FROM pg_locks"
        " WHERE locktype = 'advisory' AND objid = :k AND granted AND pid {} pg_backend_pid()"
    )
    k = {"k": PG_WRITER_LOCK & 0xFFFFFFFF}
    with store.tx() as conn:  # every transaction (each one a potential writer) holds it
        assert conn.execute(text(q.format("=")), k).scalar_one() == 1
    with store.tx() as conn:  # and the earlier one released it at commit: no other session holds it now
        assert conn.execute(text(q.format("<>")), k).scalar_one() == 0
