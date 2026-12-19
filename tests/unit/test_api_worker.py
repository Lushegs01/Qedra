"""External job workers (`qedra api worker`): the API only records jobs; workers claim and run them, never twice."""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text, update

from qedra.api.app import create_app
from qedra.api.jobs import JobQueue, Status, Worker, jobs, run_job
from qedra.core.runtime.store import make_engine

TOKEN = "api-token-0123456789"  # noqa: S105 - test token


def db(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'jobs.db'}"


def test_api_records_jobs_and_a_worker_runs_them(tmp_path: Path) -> None:
    ran: list[dict[str, Any]] = []
    eng = make_engine(db(tmp_path))
    app = create_app(eng, TOKEN, tmp_path, runners={"policy_analysis": lambda p: {"echo": p}}, external_worker=True)
    c = TestClient(app)
    h = {"Authorization": f"Bearer {TOKEN}"}
    jid = c.post("/v1/policy/analyses", json={"source": "x"}, headers=h).json()["job"]
    time.sleep(0.2)
    assert c.get(f"/v1/jobs/{jid}", headers=h).json()["status"] == "queued", "the API itself runs nothing"

    def runner(p: dict[str, Any]) -> dict[str, Any]:
        ran.append(p)
        return {"ok": True}

    w = Worker(make_engine(db(tmp_path)), {"policy_analysis": runner})  # its own engine, as in its own process
    assert w.run_once() is True
    assert w.run_once() is False
    j = c.get(f"/v1/jobs/{jid}", headers=h).json()
    assert (j["status"], j["result"]) == ("done", {"ok": True})
    assert len(ran) == 1


def test_api_restart_leaves_external_jobs_alone(tmp_path: Path) -> None:
    eng = make_engine(db(tmp_path))
    q = JobQueue(eng, {"scan": dict}, inline=False)
    jid = q.submit("scan", {})
    JobQueue(make_engine(db(tmp_path)), {"scan": dict}, inline=False)  # the API restarts
    assert q.get(jid)["status"] == "queued"  # type: ignore[index]


def test_several_workers_never_run_a_job_twice(tmp_path: Path) -> None:
    eng = make_engine(db(tmp_path))
    q = JobQueue(eng, {"scan": dict}, inline=False)
    ids = [q.submit("scan", {"n": i}) for i in range(30)]
    seen: list[int] = []
    lock = threading.Lock()

    def runner(p: dict[str, Any]) -> dict[str, Any]:
        with lock:
            seen.append(p["n"])
        return {}

    workers = [Worker(make_engine(db(tmp_path)), {"scan": runner}) for _ in range(4)]

    def drain(w: Worker) -> None:
        while w.run_once():
            pass

    ts = [threading.Thread(target=drain, args=(w,)) for w in workers]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(seen) == list(range(30))
    assert {q.get(i)["status"] for i in ids} == {"done"}  # type: ignore[index]


def test_failed_job_is_failed_not_done(tmp_path: Path) -> None:
    eng = make_engine(db(tmp_path))
    q = JobQueue(eng, {"scan": dict}, inline=False)
    jid = q.submit("scan", {})

    def boom(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("sandbox exploded")

    Worker(eng, {"scan": boom}).run_once()
    j = q.get(jid)
    assert j is not None
    assert (j["status"], j["result"]) == ("failed", None)
    assert "sandbox exploded" in j["error"]


def test_stale_running_job_is_failed_and_its_late_result_ignored(tmp_path: Path) -> None:
    eng = make_engine(db(tmp_path))
    q = JobQueue(eng, {"scan": dict}, inline=False)
    jid = q.submit("scan", {})
    w = Worker(eng, {"scan": dict}, stale_after=timedelta(minutes=10))
    claimed = w.claim()
    assert claimed is not None
    with eng.begin() as c:
        old = "2000-01-01T00:00:00+00:00"
        c.execute(update(jobs).where(jobs.c.id == jid).values(started_at=old, heartbeat_at=old))
    assert w.fail_stale() == 1
    run_job(eng, {"scan": lambda p: {"late": True}}, *claimed)  # the lost worker finishes after all
    j = q.get(jid)
    assert j is not None
    assert j["status"] == Status.FAILED.value, "a job failed as interrupted stays failed"


def test_worker_only_claims_kinds_it_runs(tmp_path: Path) -> None:
    eng = make_engine(db(tmp_path))
    q = JobQueue(eng, {"scan": dict, "policy_analysis": dict}, inline=False)
    q.submit("scan", {})
    assert Worker(eng, {"policy_analysis": dict}).run_once() is False


def test_a_long_job_with_a_live_worker_is_not_failed(tmp_path: Path) -> None:
    """Another worker's stale sweep must not fail a job whose worker is still beating, however old the job."""
    eng = make_engine(db(tmp_path))
    q = JobQueue(eng, {"scan": dict}, inline=False)
    jid = q.submit("scan", {})
    running = Worker(eng, {"scan": dict}, stale_after=timedelta(minutes=10))
    sweeper = Worker(eng, {"scan": dict}, stale_after=timedelta(minutes=10))
    claimed = running.claim()
    assert claimed is not None
    with eng.begin() as c:  # started long ago, as a long scan would have
        c.execute(update(jobs).where(jobs.c.id == jid).values(started_at="2000-01-01T00:00:00+00:00",
                                                                heartbeat_at="2000-01-01T00:00:00+00:00"))  # fmt: skip
    running._active.add(jid)
    running.beat()
    assert sweeper.fail_stale() == 0
    run_job(eng, {"scan": lambda p: {"ok": True}}, *claimed)
    j = q.get(jid)
    assert j is not None
    assert j["status"] == Status.DONE.value, "its result is kept"


def test_worker_heartbeats_while_a_job_runs(tmp_path: Path) -> None:
    eng = make_engine(db(tmp_path))
    q = JobQueue(eng, {"scan": dict}, inline=False)
    jid = q.submit("scan", {})
    release = threading.Event()
    seen: list[str | None] = []

    def slow(p: dict[str, Any]) -> dict[str, Any]:
        release.wait(5)
        return {}

    w = Worker(eng, {"scan": slow}, stale_after=timedelta(seconds=3), heartbeat_s=0.2, poll_s=0.05)
    t = threading.Thread(target=w.run, daemon=True)
    t.start()
    for _ in range(50):
        time.sleep(0.1)
        with eng.connect() as c:
            seen.append(c.execute(jobs.select().where(jobs.c.id == jid)).mappings().one()["heartbeat_at"])
        if len({s for s in seen if s}) >= 2:
            break
    release.set()
    w.stop()
    t.join(5)
    assert len({s for s in seen if s}) >= 2, "the heartbeat moved while the job ran"


def test_heartbeat_column_added_to_an_older_table(tmp_path: Path) -> None:
    url = db(tmp_path)
    old = create_engine(url)
    with old.begin() as c:
        c.execute(text("CREATE TABLE api_jobs (id VARCHAR(36) PRIMARY KEY, kind VARCHAR(32) NOT NULL, "
                       "status VARCHAR(16) NOT NULL, params TEXT NOT NULL, result TEXT, error TEXT, "
                       "created_at VARCHAR(40) NOT NULL, started_at VARCHAR(40), "
                       "finished_at VARCHAR(40))"))  # fmt: skip
    Worker(make_engine(url), {"scan": dict})
    assert "heartbeat_at" in {c["name"] for c in inspect(old).get_columns("api_jobs")}


def test_stale_after_must_allow_several_heartbeats(tmp_path: Path) -> None:
    import pytest  # noqa: PLC0415

    with pytest.raises(ValueError, match="heartbeats"):
        Worker(make_engine(db(tmp_path)), {"scan": dict}, stale_after=timedelta(seconds=30), heartbeat_s=30)
