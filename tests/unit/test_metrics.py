"""Prometheus metrics on the Guard gateway and the REST API: off without a token, behind it when on, no ids or
argument values in labels."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qedra.adapters.payments.gateway import Principal, Role, create_app
from qedra.api.app import create_app as create_api
from qedra.core.metrics import Counter, Histogram, Registry
from qedra.core.runtime.store import make_engine
from tests.unit.test_guard_service import CALLER, LEAD, OLD, naira
from tests.unit.test_guard_service import env as env  # noqa: PLC0414 - re-export the fixture

MT = "metrics-token-0123456789"


def gateway(env: Any, monkeypatch: pytest.MonkeyPatch, token: str | None) -> TestClient:
    if token is None:
        monkeypatch.delenv("QEDRA_METRICS_TOKEN", raising=False)
    else:
        monkeypatch.setenv("QEDRA_METRICS_TOKEN", token)
    svc = env[0]
    tokens = {"tok-agent": Principal(Role.AGENT, caller=CALLER),
              "tok-lead": Principal(Role.APPROVER, approver=LEAD, tenant="t1")}  # fmt: skip
    return TestClient(create_app(svc, tokens), raise_server_exceptions=False)


def call(c: TestClient, amount: int, ref: str) -> int:
    body = {"tool": "transfer_funds", "arguments": {"amount": amount, "to": OLD, "reference": ref}}
    return c.post("/v1/check", json=body, headers={"Authorization": "Bearer tok-agent"}).status_code


def test_metrics_are_off_without_a_token(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c = gateway(env, monkeypatch, None)
    assert c.get("/metrics").status_code == 404


def test_gateway_metrics(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c = gateway(env, monkeypatch, MT)
    assert call(c, naira(1_000), "a") == 200
    assert call(c, naira(2_000_000), "b") == 202
    assert call(c, naira(6_000_000), "c") == 403
    c.post("/v1/held/some-id/approve", headers={"Authorization": "Bearer tok-lead"})
    assert c.get("/metrics").status_code == 401
    assert c.get("/metrics", headers={"Authorization": "Bearer wrong-token-0123456"}).status_code == 401
    r = c.get("/metrics", headers={"Authorization": f"Bearer {MT}"})
    assert r.status_code == 200
    text = r.text
    for verdict in ("allow", "hold", "deny"):
        assert f'qedra_guard_decisions_total{{verdict="{verdict}"}} 1' in text
    assert 'qedra_guard_http_requests_total{route="/v1/check",method="POST",status="200"} 1' in text
    assert 'route="/v1/held/{action_id}/approve"' in text, "route templates, not raw paths"
    assert "some-id" not in text
    assert str(naira(1_000)) not in text, "no argument values"
    assert 'qedra_guard_http_request_seconds_count{route="/v1/check",method="POST"} 3' in text
    assert "qedra_build_info{version=" in text


def test_short_metrics_token_refused(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="16 characters"):
        gateway(env, monkeypatch, "short")


def test_api_metrics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QEDRA_METRICS_TOKEN", MT)
    app = create_api(make_engine("sqlite:///:memory:"), "api-token-0123456789", tmp_path, runners={"scan": dict,
                     "policy_analysis": dict})  # fmt: skip
    c = TestClient(app)
    c.get("/v1/health")
    text = c.get("/metrics", headers={"Authorization": f"Bearer {MT}"}).text
    assert 'qedra_api_http_requests_total{route="/v1/health",method="GET",status="200"} 1' in text
    assert "qedra_api_jobs_pending 0" in text


def test_exposition_format() -> None:
    reg = Registry("x")
    c = reg.counter("things_total", "Things", ("kind",))
    c.inc(kind='a"b')
    h = reg.histogram("t_seconds", "Time")
    h.observe(0.003)
    h.observe(20)
    out = reg.render()
    assert 'x_things_total{kind="a\\"b"} 1' in out
    assert 'x_t_seconds_bucket{le="0.0025"} 0' in out
    assert 'x_t_seconds_bucket{le="0.005"} 1' in out
    assert 'x_t_seconds_bucket{le="+Inf"} 2' in out
    assert "x_t_seconds_count 2" in out
    assert isinstance(c, Counter)
    assert isinstance(h, Histogram)
