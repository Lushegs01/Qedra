"""Token-bucket rate limiting for QEDRA's HTTP front doors (M13, docs/SECURITY_REVIEW.md #26).

A refused request is answered before any decision is made, so it is never recorded as an action and never counts
towards a policy aggregate. That is safe in the fail-closed sense: a caller that is refused simply does not get its
call made, and every client treats an answer other than ``allow`` as "do not execute".

Limits are kept in memory, per process. With several processes behind one address, each enforces its own share,
so the effective limit is the configured one times the number of processes.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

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
