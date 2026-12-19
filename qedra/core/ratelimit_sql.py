"""Token buckets kept in the database, shared by every process that uses the same database (M13 follow-up).

``qedra.core.ratelimit.Limiter`` keeps its buckets in memory, so N processes behind one address together allow N
times the configured rate, and a restart refills every bucket. ``SqlLimiter`` keeps them in one table instead:
every Guard or API process pointed at the same Postgres (or SQLite file) draws from the same buckets.

Each ``take`` is one atomic upsert (``INSERT ... ON CONFLICT DO UPDATE ... RETURNING``): the refill, the decision
and the new level are computed by the database in a single statement, so two processes taking from one bucket at
once cannot both spend its last token. It uses its own connection pool without Guard's writer lock, so rate limiting
never waits behind decisions.

If the database cannot be reached, ``take`` refuses (fail closed). Guard could not record a decision without its
database either, so refusing early changes no outcome; it only answers sooner.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.pool import StaticPool

from qedra.core.ratelimit import Outcome, Rate

log = logging.getLogger(__name__)

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS qedra_rate_buckets ("
    " scope VARCHAR(64) NOT NULL, key VARCHAR(256) NOT NULL,"
    " tokens DOUBLE PRECISION NOT NULL, at DOUBLE PRECISION NOT NULL,"
    " ok BOOLEAN NOT NULL, refused INTEGER NOT NULL,"
    " PRIMARY KEY (scope, key))"
)

# level = min(burst, tokens + elapsed * rate); allowed when level >= 1. ``refused`` counts refusals since the last
# allowed request, so the caller can log the first refusal only. The SQL differs only in min/LEAST.
_TAKE = """
INSERT INTO qedra_rate_buckets AS b (scope, key, tokens, at, ok, refused)
VALUES (:scope, :key, :burst - 1, :now, TRUE, 0)
ON CONFLICT (scope, key) DO UPDATE SET
  ok = ({lvl}) >= 1,
  refused = CASE WHEN ({lvl}) >= 1 THEN 0 ELSE b.refused + 1 END,
  tokens = CASE WHEN ({lvl}) >= 1 THEN ({lvl}) - 1 ELSE ({lvl}) END,
  at = :now
RETURNING tokens, ok, refused
"""
_LEVEL = {
    "postgresql": "LEAST(:burst, b.tokens + GREATEST(0, :now - b.at) * :rate)",
    "sqlite": "min(:burst, b.tokens + max(0, :now - b.at) * :rate)",
}
_PRUNE_EVERY_S = 60.0


def rate_engine(url: str) -> Engine:
    """A small pool of its own for the buckets table (no Guard writer lock)."""
    if url.startswith("postgres") and not url.startswith("postgresql+psycopg://"):
        raise ValueError("use a postgresql+psycopg:// URL (install the 'postgres' extra)")
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite") and ":memory:" in url:
        kwargs = {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
    elif url.startswith("postgresql"):
        kwargs = {"pool_size": 4, "max_overflow": 4, "pool_pre_ping": True}
    eng = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(eng, "connect")
        def _connect(dbapi_conn: Any, _rec: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

    with eng.begin() as conn:
        conn.execute(text(_SCHEMA))
    return eng


class SqlLimiter:
    """Same contract as ``qedra.core.ratelimit.Limiter.take``; buckets live in ``qedra_rate_buckets`` under
    ``scope`` (one scope per limiter, e.g. ``guard:token``), so several limiters can share one table."""

    def __init__(
        self, rate: Rate, engine: Engine, scope: str, *, clock: Callable[[], float] = time.time
    ) -> None:  # wall clock, not monotonic: several processes, possibly on several machines, compare times
        self.rate = rate
        self.engine = engine
        self.scope = scope
        self._clock = clock
        dialect = engine.dialect.name
        if dialect not in _LEVEL:
            raise ValueError(f"shared rate limits need Postgres or SQLite, not {dialect}")
        self._take = text(_TAKE.format(lvl=_LEVEL[dialect]))
        self._lock = threading.Lock()
        self._pruned_at = 0.0

    def take(self, key: str) -> Outcome:
        now = self._clock()
        params = {"scope": self.scope, "key": key[:256], "burst": float(self.rate.burst),
                  "rate": self.rate.per_second, "now": now}  # fmt: skip
        try:
            with self.engine.begin() as conn:
                tokens, ok, refused = conn.execute(self._take, params).one()
            self._maybe_prune(now)
        except Exception as e:
            log.error("shared rate limit unavailable (%s): refusing", type(e).__name__)
            return Outcome(allowed=False, retry_after=1.0, newly_limited=False)
        if ok:
            return Outcome(allowed=True, retry_after=0.0, newly_limited=False)
        return Outcome(allowed=False, retry_after=(1.0 - float(tokens)) / self.rate.per_second,
                       newly_limited=int(refused) == 1)  # fmt: skip

    def _maybe_prune(self, now: float) -> None:
        """Drop buckets that have refilled completely (forgetting them changes nothing), at most once a minute."""
        with self._lock:
            if now - self._pruned_at < _PRUNE_EVERY_S:
                return
            self._pruned_at = now
        full_after = self.rate.burst / self.rate.per_second
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM qedra_rate_buckets WHERE scope = :scope AND at < :before"),
                         {"scope": self.scope, "before": now - full_after - _PRUNE_EVERY_S})  # fmt: skip
