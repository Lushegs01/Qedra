"""M13 rate limiting (docs/SECURITY_REVIEW.md #26): token buckets, client address behind a proxy, and the gateway's
429 answers. A refused request must never be decided, recorded, or counted in a policy aggregate."""

from __future__ import annotations

import ipaddress
import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from qedra.adapters.payments.gateway import Principal, Role, create_app
from qedra.adapters.payments.serve import RateLimitConf
from qedra.core.ratelimit import Limiter, Rate, RateLimits, client_address, masked
from tests.unit.test_guard_service import CALLER, LEAD, OLD, naira
from tests.unit.test_guard_service import env as env  # noqa: PLC0414 - re-export the fixture


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


# --- the bucket -------------------------------------------------------------------------------------------------


def test_burst_then_refuse_then_refill() -> None:
    clock = Clock()
    lim = Limiter(Rate(per_second=2.0, burst=3), clock=clock)
    assert [lim.take("a").allowed for _ in range(4)] == [True, True, True, False]
    out = lim.take("a")
    assert not out.allowed
    assert out.retry_after == pytest.approx(0.5)
    clock.t += 0.5
    assert lim.take("a").allowed
    assert not lim.take("a").allowed
    clock.t += 10
    assert [lim.take("a").allowed for _ in range(4)] == [True, True, True, False]  # refills to burst, not beyond


def test_keys_are_independent() -> None:
    lim = Limiter(Rate(per_second=1.0, burst=1), clock=Clock())
    assert lim.take("a").allowed
    assert not lim.take("a").allowed
    assert lim.take("b").allowed


def test_newly_limited_is_reported_once_per_episode() -> None:
    clock = Clock()
    lim = Limiter(Rate(per_second=1.0, burst=1), clock=clock)
    lim.take("a")
    assert [lim.take("a").newly_limited for _ in range(3)] == [True, False, False]
    clock.t += 1
    assert lim.take("a").allowed
    assert lim.take("a").newly_limited


def test_key_table_is_bounded_and_a_flood_shares_one_overflow_bucket() -> None:
    clock = Clock()
    lim = Limiter(Rate(per_second=1.0, burst=2), max_keys=2, clock=clock)
    lim.take("a")
    lim.take("b")  # both partly used: neither can be forgotten yet
    assert lim.take("c").allowed  # overflow bucket, shared ...
    assert lim.take("d").allowed
    assert not lim.take("e").allowed  # ... so a flood of new keys is limited together
    assert len(lim) == 2
    clock.t += 5  # "a" and "b" refill completely: forgetting the oldest changes nothing
    assert lim.take("f").allowed
    assert len(lim) == 2


def test_overflow_never_resets_a_limited_key() -> None:
    clock = Clock()
    lim = Limiter(Rate(per_second=0.001, burst=1), max_keys=1, clock=clock)
    assert lim.take("a").allowed
    assert not lim.take("a").allowed
    for k in ("x", "y", "z"):
        lim.take(k)
    assert not lim.take("a").allowed  # "a" was not evicted, so it did not get a fresh bucket


def test_concurrent_takes_allow_exactly_the_burst() -> None:
    lim = Limiter(Rate(per_second=0.001, burst=50), clock=Clock())
    allowed: list[bool] = []
    guard = threading.Lock()

    def worker() -> None:
        for _ in range(20):
            ok = lim.take("k").allowed
            with guard:
                allowed.append(ok)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(allowed) == 50


@pytest.mark.parametrize(("per_second", "burst"), [(0, 1), (-1, 1), (float("inf"), 1), (float("nan"), 1), (1, 0)])
def test_invalid_rates_are_refused(per_second: float, burst: int) -> None:
    with pytest.raises(ValueError, match="must be"):
        Rate(per_second=per_second, burst=burst)


# --- who a request is limited as --------------------------------------------------------------------------------

TRUSTED = (ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("::1/128"))


@pytest.mark.parametrize(
    ("peer", "xff", "want"),
    [
        ("203.0.113.9", "198.51.100.1", "203.0.113.9"),  # untrusted peer: its header is ignored
        ("10.0.0.2", "198.51.100.1", "198.51.100.1"),  # trusted proxy: the client it saw
        ("10.0.0.2", "1.2.3.4, 198.51.100.1", "198.51.100.1"),  # a forged first hop does not help
        ("10.0.0.2", "198.51.100.1, 10.0.0.7", "198.51.100.1"),  # two trusted proxies in a row
        ("10.0.0.2", "10.0.0.3, 10.0.0.7", "10.0.0.2"),  # nothing untrusted: the peer itself
        ("10.0.0.2", "not-an-ip, 198.51.100.1", "198.51.100.1"),
        ("10.0.0.2", "198.51.100.1, garbage", "10.0.0.2"),  # malformed last hop: do not guess
        ("10.0.0.2", None, "10.0.0.2"),
        ("::1", "2001:db8::5", "2001:db8::5"),
        ("testclient", "198.51.100.1", "testclient"),
        (None, None, "unknown"),
    ],
)
def test_client_address(peer: str | None, xff: str | None, want: str) -> None:
    assert client_address(peer, xff, TRUSTED) == want


def test_logged_addresses_are_masked() -> None:
    assert masked("198.51.100.77") == "198.51.100.0/24"
    assert masked("2001:db8:1:2:3::9") == "2001:db8:1::/48"
    assert masked("testclient") == "unknown"


# --- the gateway ------------------------------------------------------------------------------------------------

AGENT, AGENT2, LEAD_T = "tok-agent", "tok-agent-2", "tok-lead"
SLOW = 0.0001  # effectively no refill during a test


def gateway(svc: Any, limits: RateLimits, client: tuple[str, int] = ("testclient", 50000)) -> TestClient:
    tokens = {
        AGENT: Principal(Role.AGENT, caller=CALLER),
        AGENT2: Principal(Role.AGENT, caller=CALLER),
        LEAD_T: Principal(Role.APPROVER, approver=LEAD, tenant="t1"),
    }
    return TestClient(create_app(svc, tokens, limits=limits), raise_server_exceptions=False, client=client)


def check(c: TestClient, tok: str | None, ref: str, headers: dict[str, str] | None = None) -> Any:
    h = dict(headers or {})
    if tok is not None:
        h["Authorization"] = f"Bearer {tok}"
    body = {"tool": "transfer_funds", "arguments": {"amount": naira(1_000), "to": OLD, "reference": ref}}
    return c.post("/v1/check", json=body, headers=h)


def test_token_over_its_limit_gets_429_and_is_never_decided(env: Any) -> None:
    svc = env[0]
    c = gateway(svc, RateLimits(per_token=Rate(SLOW, 3)))
    assert [check(c, AGENT, f"r{i}").status_code for i in range(3)] == [200, 200, 200]
    before = len(svc.engine.store.audit_entries())
    r = check(c, AGENT, "r3")
    assert r.status_code == 429
    assert r.json() == {"verdict": "deny", "reason": "rate_limited"}
    assert int(r.headers["Retry-After"]) >= 1
    assert len(svc.engine.store.audit_entries()) == before  # no decision, no audit entry, nothing to aggregate


def test_limits_are_per_token(env: Any) -> None:
    c = gateway(env[0], RateLimits(per_token=Rate(SLOW, 1)))
    assert check(c, AGENT, "a1").status_code == 200
    assert check(c, AGENT, "a2").status_code == 429
    assert check(c, AGENT2, "b1").status_code == 200  # same agent identity, different token: its own bucket
    assert c.get("/v1/held", headers={"Authorization": f"Bearer {LEAD_T}"}).status_code == 200


def test_requests_without_a_valid_token_are_limited_by_address(env: Any) -> None:
    c = gateway(env[0], RateLimits(per_address=Rate(SLOW, 2)))
    assert [check(c, "guess-1", "x").status_code, check(c, None, "x").status_code] == [401, 401]
    assert check(c, "guess-2", "x").status_code == 429  # token guessing slows down
    assert check(c, AGENT, "ok").status_code == 200  # a valid token is not held back by the flood


def test_health_is_exempt(env: Any) -> None:
    c = gateway(env[0], RateLimits(per_address=Rate(SLOW, 1)))
    assert all(c.get("/v1/health").status_code == 200 for _ in range(5))


def test_disabled_limits_let_everything_through(env: Any) -> None:
    c = gateway(env[0], RateLimits(enabled=False, per_token=Rate(SLOW, 1)))
    assert [check(c, AGENT, f"r{i}").status_code for i in range(3)] == [200, 200, 200]


def test_forwarded_for_is_believed_only_from_a_trusted_proxy(env: Any) -> None:
    limits = RateLimits(per_address=Rate(SLOW, 1), trusted_proxies=TRUSTED)
    proxied = gateway(env[0], limits, client=("10.1.2.3", 4000))
    assert check(proxied, None, "x", {"X-Forwarded-For": "198.51.100.1"}).status_code == 401
    assert check(proxied, None, "x", {"X-Forwarded-For": "198.51.100.1"}).status_code == 429
    assert check(proxied, None, "x", {"X-Forwarded-For": "198.51.100.2"}).status_code == 401  # another client

    direct = gateway(env[0], limits, client=("203.0.113.5", 4000))
    assert check(direct, None, "x", {"X-Forwarded-For": "198.51.100.3"}).status_code == 401
    assert check(direct, None, "x", {"X-Forwarded-For": "198.51.100.4"}).status_code == 429  # header ignored


def test_rate_limiting_is_on_by_default(env: Any) -> None:
    c = gateway(env[0], RateLimits())
    codes = [check(c, None, "x").status_code for _ in range(15)]
    assert codes[:10] == [401] * 10
    assert 429 in codes[10:]


# --- config -----------------------------------------------------------------------------------------------------


def test_config_defaults_and_overrides() -> None:
    d = RateLimitConf().limits()
    assert d.enabled
    assert (d.per_token.per_second, d.per_token.burst, d.per_address.burst) == (20, 60, 10)
    cfg = RateLimitConf.model_validate(
        {"per_token": {"per_second": 5, "burst": 7}, "trusted_proxies": ["172.16.0.0/12"]}
    ).limits()
    assert (cfg.per_token.per_second, cfg.per_token.burst) == (5, 7)
    assert list(cfg.trusted_proxies) == [ipaddress.ip_network("172.16.0.0/12")]


@pytest.mark.parametrize(
    "bad",
    [
        {"trusted_proxies": ["172.16.0.1/12"]},  # host bits set: probably a typo
        {"trusted_proxies": ["not a network"]},
        {"per_token": {"per_second": 0, "burst": 1}},
        {"per_address": {"per_second": 1, "burst": 0}},
        {"per_token": {"per_second": 1, "burst": 1, "extra": 1}},
    ],
)
def test_bad_config_stops_the_server(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RateLimitConf.model_validate(bad)
