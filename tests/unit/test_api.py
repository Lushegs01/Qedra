"""REST API (spec 9): auth, project confinement, the job queue's lifecycle, and a real policy-analysis job."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qedra.api.app import create_app, policy_runner, resolve_project
from qedra.api.jobs import JobQueue
from qedra.core.runtime.store import make_engine
from qedra.report.sarif_schema import errors as sarif_errors

ROOT = Path(__file__).parents[2]
PAYOUT = ROOT / "examples" / "payout-agent"
TOKEN = "test-token-0123456789"  # noqa: S105 - a test-only bearer token
H = {"Authorization": f"Bearer {TOKEN}"}


def _payout(name: str) -> dict[str, Any]:
    return {"source": (PAYOUT / name).read_text(), "file": name,
            "tools": json.loads((PAYOUT / "tools.json").read_text()),
            "overlay": json.loads((PAYOUT / "overlay.json").read_text())}  # fmt: skip


def _wait(c: TestClient, jid: str, timeout: float = 120) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        j: dict[str, Any] = c.get(f"/v1/jobs/{jid}", headers=H).json()
        if j["status"] in {"done", "failed"}:
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    (tmp_path / "proj").mkdir()
    return TestClient(create_app(make_engine(), TOKEN, tmp_path), raise_server_exceptions=False)


def test_every_route_but_health_needs_the_token(client: TestClient) -> None:
    assert client.get("/v1/health").status_code == 200
    assert client.get("/v1/jobs").status_code == 401
    assert client.get("/v1/jobs", headers={"Authorization": "Bearer wrong-token-xxxxxxxx"}).status_code == 401
    assert client.get("/v1/jobs", headers=H).status_code == 200


def test_short_tokens_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="16"):
        create_app(make_engine(), "short", tmp_path)


@pytest.mark.parametrize("bad", ["/etc", "../", "proj/../..", "missing"])
def test_scans_are_confined_to_the_root(client: TestClient, bad: str) -> None:
    r = client.post("/v1/scans", json={"project": bad}, headers=H)
    assert r.status_code == 400


def test_symlink_escape_is_refused(tmp_path: Path) -> None:
    (tmp_path / "root").mkdir()
    (tmp_path / "root" / "link").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="inside"):
        resolve_project(tmp_path / "root", "link")


def test_parse_reports_syntax_and_type_errors_with_positions(client: TestClient) -> None:
    ok = client.post("/v1/policy/parse", json=_payout("fixed.plx"), headers=H).json()
    assert ok["ok"] is True
    broken = {**_payout("fixed.plx"), "source": 'policy p for tool "transfer_funds" {\n  allow when\n}'}
    syn = client.post("/v1/policy/parse", json=broken, headers=H).json()
    assert syn["ok"] is False
    assert syn["errors"][0]["line"] == 3
    typed = {**_payout("fixed.plx"), "source": 'policy p for tool "transfer_funds" {\n  allow when call.nope > 1\n}'}
    ty = client.post("/v1/policy/parse", json=typed, headers=H).json()
    assert ty["ok"] is False
    assert ty["errors"][0]["line"] == 2


def test_policy_analysis_job_finds_and_replays_the_naive_loophole(client: TestClient) -> None:
    jid = client.post("/v1/policy/analyses", json=_payout("naive.plx"), headers=H).json()["job"]
    j = _wait(client, jid)
    assert j["status"] == "done", j
    (goal,) = j["result"]["report"]["goals"]
    assert goal["status"] == "loophole"
    assert goal["replayed"] is True
    md = client.get(f"/v1/jobs/{jid}/report?format=md", headers=H)
    assert "loophole" in md.text
    sarif = client.get(f"/v1/jobs/{jid}/report?format=sarif", headers=H).json()
    assert sarif_errors(sarif) == []


def test_a_failing_job_is_recorded_as_failed_not_done(tmp_path: Path) -> None:
    def boom(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("analyser crashed")

    c = TestClient(create_app(make_engine(), TOKEN, tmp_path, runners={"policy_analysis": boom}))
    jid = c.post("/v1/policy/analyses", json=_payout("naive.plx"), headers=H).json()["job"]
    j = _wait(c, jid)
    assert j["status"] == "failed"
    assert "analyser crashed" in j["error"]
    assert c.get(f"/v1/jobs/{jid}/report", headers=H).status_code == 409


def test_jobs_running_at_shutdown_are_marked_interrupted_on_restart(tmp_path: Path) -> None:
    eng = make_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    gate = threading.Event()

    def slow(_: dict[str, Any]) -> dict[str, Any]:
        gate.wait(5)
        return {}

    q1 = JobQueue(eng, {"x": slow})
    jid = q1.submit("x", {})
    time.sleep(0.2)
    q2 = JobQueue(eng, {"x": slow})  # a new process starting on the same store
    j = q2.get(jid)
    assert j is not None
    assert j["status"] == "failed"
    assert "interrupted" in j["error"]
    gate.set()
    q1.shutdown()
    q2.shutdown()


def test_policy_runner_rejects_a_policy_for_an_unknown_tool() -> None:
    body = {**_payout("naive.plx"), "source": 'policy p for tool "nope" {\n  allow when true\n}'}
    with pytest.raises(ValueError, match="nope"):
        policy_runner(body)


def test_job_list_carries_a_verdict_summary_but_not_the_result(tmp_path: Path) -> None:
    report = {"properties": [{"outcome": "PROVEN", "applies": True}, {"outcome": "VIOLATED", "applies": True},
                             {"outcome": "UNKNOWN", "applies": False},
                             {"outcome": "UNKNOWN", "applies": None}]}  # fmt: skip
    q = JobQueue(
        make_engine(f"sqlite:///{tmp_path / 'jobs.db'}"),
        {"scan": lambda _: {"reports": [report, report]}, "x": lambda _: {}},
    )
    scan, other = q.submit("scan", {}), q.submit("x", {})
    end = time.monotonic() + 10
    while time.monotonic() < end and any(j["status"] != "done" for j in q.list()):
        time.sleep(0.02)
    by_id = {j["id"]: j for j in q.list()}
    # applies=None (the probe failed) counts as UNKNOWN; only applies=False is left out.
    assert by_id[scan]["summary"] == {"PROVEN": 2, "VIOLATED": 2, "UNKNOWN": 2}
    assert by_id[scan]["result"] is None
    assert by_id[other]["summary"] is None
    assert "summary" not in (q.get(scan) or {})
    q.shutdown()
