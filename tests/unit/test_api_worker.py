"""External job workers (`qedra api worker`): the API only records jobs; workers claim and run them, never twice."""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import update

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
        c.execute(update(jobs).where(jobs.c.id == jid).values(started_at="2000-01-01T00:00:00+00:00"))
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
