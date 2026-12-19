"""Shared rate-limit buckets (``qedra.core.ratelimit_sql``): several limiters on one database behave as one.

Runs on SQLite files here; set QEDRA_TEST_DATABASE_URL (postgresql+psycopg://...) to run the same tests on Postgres.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from qedra.core.ratelimit import Rate, RateLimits, make_limiter
from qedra.core.ratelimit_sql import SqlLimiter, rate_engine


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def url(tmp_path: Path) -> str:
    pg = os.environ.get("QEDRA_TEST_DATABASE_URL")
    if pg:
        with create_engine(pg).begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS qedra_rate_buckets"))
        return pg
    return f"sqlite:///{tmp_path / 'rl.db'}"


def test_two_processes_share_one_bucket(url: str) -> None:
    clock = Clock()
    rate = Rate(per_second=1.0, burst=3)
    a = SqlLimiter(rate, rate_engine(url), "guard:token", clock=clock)  # separate pools, as in separate processes
    b = SqlLimiter(rate, rate_engine(url), "guard:token", clock=clock)
    assert [a.take("k").allowed, b.take("k").allowed, a.take("k").allowed] == [True, True, True]
    first = b.take("k")
    assert (first.allowed, first.newly_limited) == (False, True)
    assert first.retry_after == pytest.approx(1.0)
    again = a.take("k")
    assert (again.allowed, again.newly_limited) == (False, False), "only the first refusal is reported as new"
    clock.t += 1.0
    assert b.take("k").allowed, "refills at the configured rate"
    assert not a.take("k").allowed


def test_keys_and_scopes_are_separate(url: str) -> None:
    clock = Clock()
    eng = rate_engine(url)
    tok = SqlLimiter(Rate(per_second=1.0, burst=1), eng, "api:token", clock=clock)
    addr = SqlLimiter(Rate(per_second=1.0, burst=1), eng, "api:address", clock=clock)
    assert [tok.take("x").allowed, addr.take("x").allowed, tok.take("y").allowed] == [True, True, True]
    assert not tok.take("x").allowed


def test_concurrent_takes_never_overspend(url: str) -> None:
    clock = Clock()
    limiters = [SqlLimiter(Rate(per_second=0.001, burst=20), rate_engine(url), "s", clock=clock) for _ in range(4)]
    allowed = []
    lock = threading.Lock()

    def worker(lim: SqlLimiter) -> None:
        for _ in range(15):
            ok = lim.take("hot").allowed
            with lock:
                allowed.append(ok)

    threads = [threading.Thread(target=worker, args=(lim,)) for lim in limiters]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(allowed) == 20, "60 attempts on a bucket of 20 allow exactly 20"


def test_unreachable_database_refuses() -> None:
    lim = SqlLimiter(Rate(per_second=1.0, burst=5), rate_engine("sqlite:///:memory:"), "s")
    with lim.engine.begin() as conn:
        conn.execute(text("DROP TABLE qedra_rate_buckets"))
    out = lim.take("k")
    assert (out.allowed, out.retry_after) == (False, 1.0)


def test_full_buckets_are_pruned(url: str) -> None:
    clock = Clock()
    lim = SqlLimiter(Rate(per_second=1.0, burst=2), rate_engine(url), "p", clock=clock)
    lim.take("old")
    clock.t += 3600
    lim.take("new")
    with lim.engine.begin() as conn:
        keys = {r[0] for r in conn.execute(text("SELECT key FROM qedra_rate_buckets WHERE scope = 'p'"))}
    assert keys == {"new"}


def test_make_limiter_picks_memory_or_shared(url: str) -> None:
    mem = make_limiter(Rate(per_second=1.0, burst=1), RateLimits(), "x")
    shared = make_limiter(Rate(per_second=1.0, burst=1), RateLimits(shared_url=url), "x")
    assert type(mem).__name__ == "Limiter"
    assert isinstance(shared, SqlLimiter)
