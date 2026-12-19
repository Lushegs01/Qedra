"""Token-bucket rate limiting for QEDRA's HTTP front doors (M13, docs/SECURITY_REVIEW.md #26).

A refused request is answered before any decision is made, so it is never recorded as an action and never counts
towards a policy aggregate. That is safe in the fail-closed sense: a caller that is refused simply does not get its
call made, and every client treats an answer other than ``allow`` as "do not execute".

By default limits are kept in memory, per process: with several processes behind one address, each enforces its own
share, so the effective limit is the configured one times the number of processes. With ``RateLimits.shared_url``
set, every process draws from the same buckets in that database instead (``qedra.core.ratelimit_sql``).
"""

from __future__ import annotations

import ipaddress
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

OVERFLOW = "\x00overflow"


@dataclass(frozen=True)
class Rate:
    """``burst`` requests at once, refilled at ``per_second``. Not money: floats are fine here."""

    per_second: float
    burst: int

    def __post_init__(self) -> None:
        if not (self.per_second > 0 and math.isfinite(self.per_second)):
            raise ValueError("per_second must be a positive number")
        if self.burst < 1:
            raise ValueError("burst must be at least 1")


@dataclass(frozen=True)
class Outcome:
    allowed: bool
    retry_after: float  # seconds until one request would be allowed; 0.0 when allowed
    newly_limited: bool  # first refusal since this key was last allowed (log once, not per request)


class Taker(Protocol):
    """What a front door needs from a limiter: in memory (``Limiter``) or shared (``ratelimit_sql.SqlLimiter``)."""

    def take(self, key: str) -> Outcome: ...


class Limiter:
    """Thread-safe token buckets keyed by caller.

    At most ``max_keys`` buckets are kept. A new key past that limit takes the place of the least recently used
    bucket only if that bucket has refilled completely (forgetting it changes nothing). Otherwise the new key shares
    one overflow bucket, so a flood of distinct keys cannot grow memory or reset its own buckets.
    """

    def __init__(self, rate: Rate, *, max_keys: int = 10_000, clock: Callable[[], float] = time.monotonic) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be at least 1")
        self.rate = rate
        self.max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()  # key -> (tokens, at)
        self._overflow: tuple[float, float] | None = None  # kept apart: it never takes a key's place
        self._limited: set[str] = set()

    def _level(self, key: str, now: float) -> float:
        held = self._overflow if key == OVERFLOW else self._buckets.get(key)
        tokens, at = held if held is not None else (float(self.rate.burst), now)
        return min(float(self.rate.burst), tokens + max(0.0, now - at) * self.rate.per_second)

    def _store(self, key: str, tokens: float, now: float) -> None:
        if key == OVERFLOW:
            self._overflow = (tokens, now)
        else:
            self._buckets[key] = (tokens, now)
            self._buckets.move_to_end(key)

    def _slot(self, key: str, now: float) -> str:
        if key in self._buckets or len(self._buckets) < self.max_keys:
            return key
        oldest = next(iter(self._buckets))
        if self._level(oldest, now) >= self.rate.burst:
            del self._buckets[oldest]
            self._limited.discard(oldest)
            return key
        return OVERFLOW

    def take(self, key: str) -> Outcome:
        with self._lock:
            now = self._clock()
            slot = OVERFLOW if key == OVERFLOW else self._slot(key, now)
            tokens = self._level(slot, now)
            if tokens >= 1.0:
                self._store(slot, tokens - 1.0, now)
                self._limited.discard(slot)
                return Outcome(allowed=True, retry_after=0.0, newly_limited=False)
            self._store(slot, tokens, now)
            first = slot not in self._limited
            self._limited.add(slot)
            return Outcome(allowed=False, retry_after=(1.0 - tokens) / self.rate.per_second, newly_limited=first)

    def __len__(self) -> int:
        with self._lock:
            return len(self._buckets)


IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class RateLimits:
    """Rate limits for an HTTP front door (Guard gateway, REST API). ``enabled=False`` turns them off (only for a
    proxy that limits in front, see docs/DEPLOYMENT.md). Defaults (the gateway's): 20 requests/s per token with
    bursts of 60; 2/s per address without a valid token, bursts of 10. ``trusted_proxies`` are networks whose
    ``X-Forwarded-For`` header is believed. ``shared_url``: a database URL whose buckets every process shares
    (Postgres for several machines); unset keeps them in this process's memory."""

    enabled: bool = True
    per_token: Rate = field(default_factory=lambda: Rate(per_second=20.0, burst=60))
    per_address: Rate = field(default_factory=lambda: Rate(per_second=2.0, burst=10))
    trusted_proxies: Sequence[IpNetwork] = field(
        default_factory=lambda: (ipaddress.ip_network("127.0.0.1/32"), ipaddress.ip_network("::1/128"))
    )
    max_keys: int = 10_000
    shared_url: str | None = None


_shared_engines: dict[str, object] = {}
_shared_lock = threading.Lock()


def make_limiter(rate: Rate, limits: RateLimits, scope: str) -> Taker:
    """An in-memory ``Limiter``, or a ``SqlLimiter`` over ``limits.shared_url`` (one pool per URL per process)."""
    if limits.shared_url is None:
        return Limiter(rate, max_keys=limits.max_keys)
    from qedra.core.ratelimit_sql import SqlLimiter, rate_engine  # noqa: PLC0415 - SQLAlchemy only when shared

    with _shared_lock:
        eng = _shared_engines.get(limits.shared_url)
        if eng is None:
            eng = _shared_engines[limits.shared_url] = rate_engine(limits.shared_url)
    return SqlLimiter(rate, eng, scope)  # type: ignore[arg-type]


def client_address(peer: str | None, forwarded_for: str | None, trusted: Sequence[IpNetwork]) -> str:
    """The address a request is limited by: the peer, unless the peer is a trusted proxy, in which case the last
    ``X-Forwarded-For`` hop that is not itself trusted (earlier hops can be forged by the client)."""

    def ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
        try:
            return ipaddress.ip_address(text.strip())
        except ValueError:
            return None

    def is_trusted(a: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        return any(a.version == n.version and a in n for n in trusted)

    p = ip(peer or "")
    if p is None:
        return peer or "unknown"
    if not is_trusted(p) or not forwarded_for:
        return str(p)
    for hop in reversed(forwarded_for.split(",")):
        a = ip(hop)
        if a is None:
            return str(p)  # a malformed hop: do not guess, limit the proxy's own address
        if not is_trusted(a):
            return str(a)
    return str(p)


def masked(address: str) -> str:
    """An address for the log, with the host part hidden (rule 10)."""
    try:
        a = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"
    prefix = 24 if a.version == 4 else 48
    return str(ipaddress.ip_network(f"{a}/{prefix}", strict=False))
