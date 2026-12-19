"""A durable job queue for long runs (Verify scans, policy analysis): SQLite/Postgres table + a worker pool.

Jobs survive a restart as records; a job that was running when the process stopped is marked ``failed`` with
``interrupted`` (never silently re-run, never reported as done).
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Column, Engine, MetaData, String, Table, Text, func, insert, select, update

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
)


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
        self, engine: Engine, runners: dict[str, Runner], workers: int = 1, max_pending: int | None = None
    ) -> None:
        self.engine = engine
        self.runners = runners
        self.max_pending = max_pending
        self._submit_lock = threading.Lock()
        metadata.create_all(engine)
        with engine.begin() as c:
            stale = jobs.c.status.in_([Status.RUNNING, Status.QUEUED])
            msg = "interrupted: the API process stopped"
            c.execute(update(jobs).where(stale).values(status=Status.FAILED, error=msg, finished_at=_now()))
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="qedra-job")

    def submit(self, kind: str, params: dict[str, Any]) -> str:
        if kind not in self.runners:
            raise ValueError(f"unknown job kind {kind!r}")
        jid = str(uuid.uuid4())
        with self._submit_lock, self.engine.begin() as c:
            if self.max_pending is not None and self._pending(c) >= self.max_pending:
                raise QueueFullError(f"{self.max_pending} jobs are already queued or running")
            c.execute(insert(jobs).values(id=jid, kind=kind, status=Status.QUEUED, params=json.dumps(params),
                                          created_at=_now()))  # fmt: skip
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
        try:
            result = self.runners[kind](params)
            vals: dict[str, Any] = {"status": Status.DONE, "result": json.dumps(result)}
        except Exception as e:  # recorded as failed, never as done
            log.warning("job %s (%s) failed: %s", jid, kind, type(e).__name__)
            vals = {"status": Status.FAILED, "error": f"{type(e).__name__}: {e}"[:4000]}
        with self.engine.begin() as c:
            c.execute(update(jobs).where(jobs.c.id == jid).values(finished_at=_now(), **vals))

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
        self.pool.shutdown(wait=False, cancel_futures=True)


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
