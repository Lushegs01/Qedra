"""A durable job queue for long runs (Verify scans, policy analysis): SQLite/Postgres table + workers.

Two ways to run jobs:

* **inline** (default): the API process runs them in its own thread pool. A job that was queued or running when the
  process stopped is marked ``failed`` with ``interrupted`` at the next start (never silently re-run, never done).
* **external** (``JobQueue(..., inline=False)`` plus ``Worker``): the API only records jobs; one or more
  ``qedra api worker`` processes claim queued jobs from the same database and run them. Only the workers need the
  Docker socket for scan sandboxes, so the process that faces the internet holds no root-equivalent access. A claim
  is one conditional UPDATE, so two workers never run the same job. A worker stamps ``heartbeat_at`` on the jobs it is
  running every ``heartbeat_s``; a running job whose heartbeat is older than ``stale_after`` (its worker died) is
  marked failed, again never re-run. A long scan with a live worker is never failed for its age alone.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import Column, Engine, MetaData, String, Table, Text, func, insert, inspect, select, text, update

log = logging.getLogger("qedra.api.jobs")

metadata = MetaData()
jobs = Table(
    "api_jobs",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("kind", String(32), nullable=False),
    Column("status", String(16), nullable=False),
    Column("params", Text, nullable=False),
    Column("result", Text),
    Column("error", Text),
    Column("created_at", String(40), nullable=False),
    Column("started_at", String(40)),
    Column("finished_at", String(40)),
    Column("heartbeat_at", String(40)),  # last sign of life from the worker running it (external workers only)
)


def create_tables(engine: Engine) -> None:
    """Create the jobs table, and add columns newer versions use to a table made by an older one."""
    metadata.create_all(engine)
    have = {c["name"] for c in inspect(engine).get_columns("api_jobs")}
    if "heartbeat_at" not in have:
        with engine.begin() as c:
            c.execute(text("ALTER TABLE api_jobs ADD COLUMN heartbeat_at VARCHAR(40)"))


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


Runner = Callable[[dict[str, Any]], dict[str, Any]]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class QueueFullError(Exception):
    """Too many jobs are queued or running; the caller should retry later."""


class JobQueue:
    def __init__(
        self,
        engine: Engine,
        runners: dict[str, Runner],
        workers: int = 1,
        max_pending: int | None = None,
        *,
        inline: bool = True,
    ) -> None:
        self.engine = engine
        self.runners = runners
        self.max_pending = max_pending
        self.inline = inline
        self._submit_lock = threading.Lock()
        create_tables(engine)
        if inline:  # with external workers, queued jobs belong to them and running ones may still be running
            with engine.begin() as c:
                stale = jobs.c.status.in_([Status.RUNNING, Status.QUEUED])
                msg = "interrupted: the API process stopped"
                c.execute(update(jobs).where(stale).values(status=Status.FAILED, error=msg, finished_at=_now()))
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="qedra-job") if inline else None

    def submit(self, kind: str, params: dict[str, Any]) -> str:
        if kind not in self.runners:
            raise ValueError(f"unknown job kind {kind!r}")
        jid = str(uuid.uuid4())
        with self._submit_lock, self.engine.begin() as c:
            if self.max_pending is not None and self._pending(c) >= self.max_pending:
                raise QueueFullError(f"{self.max_pending} jobs are already queued or running")
            c.execute(insert(jobs).values(id=jid, kind=kind, status=Status.QUEUED, params=json.dumps(params),
                                          created_at=_now()))  # fmt: skip
        if self.pool is not None:
            self.pool.submit(self._run, jid, kind, params)
        return jid

    def pending(self) -> int:
        """Jobs queued or running now (the metrics gauge)."""
        with self.engine.connect() as c:
            return self._pending(c)

    @staticmethod
    def _pending(c: Any) -> int:
        q = select(func.count()).select_from(jobs).where(jobs.c.status.in_([Status.QUEUED, Status.RUNNING]))
        return int(c.execute(q).scalar_one())

    def _run(self, jid: str, kind: str, params: dict[str, Any]) -> None:
        with self.engine.begin() as c:
            c.execute(update(jobs).where(jobs.c.id == jid).values(status=Status.RUNNING, started_at=_now()))
        run_job(self.engine, self.runners, jid, kind, params)

    def get(self, jid: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            r = c.execute(select(jobs).where(jobs.c.id == jid)).mappings().first()
        return _row(dict(r)) if r else None

    def list(self, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        q = select(jobs).order_by(jobs.c.created_at.desc()).limit(limit)
        if kind:
            q = q.where(jobs.c.kind == kind)
        with self.engine.connect() as c:
            return [_row(dict(r), with_result=False) for r in c.execute(q).mappings()]

    def shutdown(self) -> None:
        if self.pool is not None:
            self.pool.shutdown(wait=False, cancel_futures=True)


def run_job(engine: Engine, runners: dict[str, Runner], jid: str, kind: str, params: dict[str, Any]) -> None:
    """Run one claimed job and record its outcome: done with a result, or failed with the error (never both)."""
    try:
        result = runners[kind](params)
        vals: dict[str, Any] = {"status": Status.DONE, "result": json.dumps(result)}
    except Exception as e:  # recorded as failed, never as done
        log.warning("job %s (%s) failed: %s", jid, kind, type(e).__name__)
        vals = {"status": Status.FAILED, "error": f"{type(e).__name__}: {e}"[:4000]}
    with engine.begin() as c:
        c.execute(
            update(jobs).where(jobs.c.id == jid, jobs.c.status == Status.RUNNING).values(finished_at=_now(), **vals)
        )


class Worker:
    """Claims queued jobs from the database and runs them (``qedra api worker``). Safe to run several."""

    def __init__(
        self,
        engine: Engine,
        runners: dict[str, Runner],
        *,
        stale_after: timedelta = timedelta(minutes=10),
        poll_s: float = 2.0,
        heartbeat_s: float = 30.0,
    ) -> None:
        if stale_after.total_seconds() < 3 * heartbeat_s:
            raise ValueError("stale_after must be at least three heartbeats, or live jobs could be failed")
        self.engine = engine
        self.runners = runners
        self.stale_after = stale_after
        self.poll_s = poll_s
        self.heartbeat_s = heartbeat_s
        self._stop = threading.Event()
        self._active: set[str] = set()
        self._active_lock = threading.Lock()
        create_tables(engine)

    def claim(self) -> tuple[str, str, dict[str, Any]] | None:
        """The oldest queued job of a kind this worker runs, now marked running by us; None if there is none."""
        kinds = list(self.runners)
        for _ in range(5):  # another worker may win the race for the oldest job; try the next one
            with self.engine.begin() as c:
                q = (select(jobs.c.id, jobs.c.kind, jobs.c.params)
                     .where(jobs.c.status == Status.QUEUED, jobs.c.kind.in_(kinds))
                     .order_by(jobs.c.created_at, jobs.c.id).limit(1))  # fmt: skip
                row = c.execute(q).first()
                if row is None:
                    return None
                now = _now()
                won = c.execute(update(jobs).where(jobs.c.id == row.id, jobs.c.status == Status.QUEUED)
                                .values(status=Status.RUNNING, started_at=now, heartbeat_at=now))  # fmt: skip
                if won.rowcount == 1:
                    return row.id, row.kind, json.loads(row.params)
        return None

    def fail_stale(self) -> int:
        """Mark running jobs with no heartbeat for ``stale_after`` as failed (their worker stopped mid-job)."""
        before = (datetime.now(UTC) - self.stale_after).isoformat(timespec="seconds")
        last_seen = func.coalesce(jobs.c.heartbeat_at, jobs.c.started_at)
        msg = "interrupted: the worker running it stopped"
        with self.engine.begin() as c:
            r = c.execute(update(jobs).where(jobs.c.status == Status.RUNNING, last_seen < before)
                          .values(status=Status.FAILED, error=msg, finished_at=_now()))  # fmt: skip
        return int(r.rowcount or 0)

    def beat(self) -> None:
        """Stamp the heartbeat of every job this worker is running."""
        with self._active_lock:
            ids = list(self._active)
        if ids:
            with self.engine.begin() as c:
                c.execute(update(jobs).where(jobs.c.id.in_(ids), jobs.c.status == Status.RUNNING)
                          .values(heartbeat_at=_now()))  # fmt: skip

    def run_once(self) -> bool:
        """Claim and run one job. False when nothing was waiting."""
        got = self.claim()
        if got is None:
            return False
        with self._active_lock:
            self._active.add(got[0])
        try:
            run_job(self.engine, self.runners, *got)
        finally:
            with self._active_lock:
                self._active.discard(got[0])
        return True

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_s):
            try:
                self.beat()
            except Exception:  # a missed beat is retried; stale_after allows several
                log.exception("worker heartbeat error")

    def run(self, threads: int = 1) -> None:
        """Run until ``stop``: ``threads`` loops, each claiming one job at a time."""
        self.fail_stale()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    busy = self.run_once()
                except Exception:  # a database hiccup must not end the worker; wait and try again
                    log.exception("worker loop error")
                    busy = False
                if not busy:
                    self._stop.wait(self.poll_s)
                    if not self._stop.is_set():
                        self.fail_stale()

        ts = [threading.Thread(target=loop, name=f"qedra-worker-{i}", daemon=True) for i in range(threads)]
        threading.Thread(target=self._heartbeat_loop, name="qedra-worker-heartbeat", daemon=True).start()
        for t in ts:
            t.start()
        try:
            while any(t.is_alive() for t in ts):
                time.sleep(0.5)
        finally:
            self._stop.set()

    def stop(self) -> None:
        self._stop.set()


def _row(r: dict[str, Any], *, with_result: bool = True) -> dict[str, Any]:
    r["params"] = json.loads(r["params"])
    result = json.loads(r["result"]) if r["result"] else None
    r["result"] = result if with_result else None
    if not with_result:
        r["summary"] = summarise(result)
    return r


def summarise(result: Any) -> dict[str, int] | None:
    """Verdict counts of a scan's applicable properties, so a job list can show each job's outcome without its
    full result. None when the result holds no scan reports (another job kind, or not finished).

    Only ``applies is False`` excludes a property: ``None`` (the applicability probe failed) stays in, as UNKNOWN,
    the same rule the reports themselves use. Never let a failed probe make a scan look proven."""
    reports = result.get("reports") if isinstance(result, dict) else None
    if not isinstance(reports, list):
        return None
    counts = {"PROVEN": 0, "VIOLATED": 0, "UNKNOWN": 0}
    for rep in reports:
        for p in rep.get("properties", []) if isinstance(rep, dict) else []:
            if isinstance(p, dict) and p.get("applies") is not False and p.get("outcome") in counts:
                counts[p["outcome"]] += 1
    return counts
