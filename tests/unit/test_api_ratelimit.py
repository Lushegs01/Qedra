"""REST API rate limits (M13, SECURITY_REVIEW #26): per token, per address without a valid token, job
submissions, and a cap on queued jobs. A refused request never creates a job."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from qedra.api.app import ApiLimits, create_app
from qedra.core.ratelimit import Rate, RateLimits
from qedra.core.runtime.store import make_engine

TOKEN = "test-token-0123456789"  # noqa: S105 - a test-only bearer token
H = {"Authorization": f"Bearer {TOKEN}"}
SLOW = Rate(per_second=0.001, burst=3)  # effectively no refill during a test


def _client(tmp_path: Path, limits: ApiLimits, runners: dict[str, Any] | None = None) -> TestClient:
    return TestClient(create_app(make_engine(), TOKEN, tmp_path, limits=limits, runners=runners),
                      raise_server_exceptions=False)  # fmt: skip


def _limits(**kw: Any) -> ApiLimits:
    req = RateLimits(per_token=kw.pop("per_token", Rate(1000, 1000)), per_address=kw.pop("per_address", SLOW))
    return ApiLimits(requests=req, submissions=kw.pop("submissions", Rate(1000, 1000)), **kw)


def test_requests_without_a_valid_token_are_limited_per_address(tmp_path: Path) -> None:
    c = _client(tmp_path, _limits())
    codes = [c.get("/v1/jobs", headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code for i in range(5)]
    assert codes == [401, 401, 401, 429, 429]  # forged X-Forwarded-For from an untrusted peer is ignored
    r = c.get("/v1/jobs", headers={"Authorization": "Bearer wrong-token-xxxxxxxx"})
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1
    assert c.get("/v1/jobs", headers=H).status_code == 200  # the real token has its own bucket
    assert c.get("/v1/health").status_code == 200


def test_the_token_is_limited(tmp_path: Path) -> None:
    c = _client(tmp_path, _limits(per_token=SLOW))
    assert [c.get("/v1/jobs", headers=H).status_code for _ in range(4)] == [200, 200, 200, 429]


def test_job_submissions_have_their_own_limit_and_a_refusal_creates_no_job(tmp_path: Path) -> None:
    hold = threading.Event()

    def blocked(_: dict[str, Any]) -> dict[str, Any]:
        hold.wait(10)
        return {"report": {}}

    c = _client(tmp_path, _limits(submissions=Rate(0.001, 2)), runners={"policy_analysis": blocked})
    body = {"source": "x"}
    codes = [c.post("/v1/policy/analyses", json=body, headers=H).status_code for _ in range(3)]
    assert codes == [202, 202, 429]
    assert len(c.get("/v1/jobs", headers=H).json()) == 2
    assert c.get("/v1/jobs", headers=H).status_code == 200  # reading is not a submission
    hold.set()


def test_submissions_are_refused_while_the_queue_is_full(tmp_path: Path) -> None:
    hold = threading.Event()

    def blocked(_: dict[str, Any]) -> dict[str, Any]:
        hold.wait(10)
        return {"report": {}}

    c = _client(tmp_path, _limits(max_pending=2), runners={"policy_analysis": blocked})
    body = {"source": "x"}
    codes = [c.post("/v1/policy/analyses", json=body, headers=H) for _ in range(3)]
    assert [r.status_code for r in codes] == [202, 202, 429]
    assert codes[2].json()["detail"].startswith("queue_full")
    assert codes[2].headers["Retry-After"] == "60"
    assert len(c.get("/v1/jobs", headers=H).json()) == 2
    hold.set()


def test_limits_can_be_turned_off(tmp_path: Path) -> None:
    c = _client(tmp_path, ApiLimits(requests=RateLimits(enabled=False, per_address=SLOW), max_pending=1))
    assert all(c.get("/v1/jobs").status_code == 401 for _ in range(10))
