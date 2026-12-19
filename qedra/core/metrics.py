"""Prometheus metrics for the Guard gateway and the REST API, in the text exposition format, without a dependency.

Only counts and timings: no amounts, account numbers, names, tokens or other personal data ever become a label.
Route labels are route templates (``/v1/held/{action_id}/approve``), never raw paths, so ids cannot multiply series.

``/metrics`` answers only a bearer token equal to ``QEDRA_METRICS_TOKEN``; with the variable unset it answers 404, so
metrics are off unless an operator turns them on.
"""

from __future__ import annotations

import hmac
import math
import os
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence

from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse

from qedra import __version__

Labels = tuple[tuple[str, str], ...]
DEFAULT_BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


def _labels(labels: Labels) -> str:
    if not labels:
        return ""
    esc = (v.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"') for _, v in labels)
    return "{" + ",".join(f'{k}="{v}"' for (k, _), v in zip(labels, esc, strict=True)) + "}"


def _num(v: float) -> str:
    if math.isinf(v):
        return "+Inf" if v > 0 else "-Inf"
    return repr(float(v)) if not float(v).is_integer() else str(int(v))


class Counter:
    def __init__(self, name: str, help_: str, labelnames: Sequence[str] = ()) -> None:
        self.name, self.help, self.labelnames = name, help_, tuple(labelnames)
        self._v: dict[Labels, float] = {}
        self._lock = threading.Lock()

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        key = tuple((n, str(labels[n])) for n in self.labelnames)
        with self._lock:
            self._v[key] = self._v.get(key, 0.0) + amount

    def value(self, **labels: str) -> float:
        return self._v.get(tuple((n, str(labels[n])) for n in self.labelnames), 0.0)

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} counter"
        with self._lock:
            items = sorted(self._v.items())
        for k, v in items:
            yield f"{self.name}{_labels(k)} {_num(v)}"


class Gauge(Counter):
    """A value read when scraped (e.g. jobs waiting), from a callback."""

    def __init__(self, name: str, help_: str, read: Callable[[], float], labels: Labels = ()) -> None:
        super().__init__(name, help_)
        self._read = read
        self._fixed = labels

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} gauge"
        try:
            v = self._read()
        except Exception:  # a failing reading is left out of the scrape, never fails it
            return
        yield f"{self.name}{_labels(self._fixed)} {_num(v)}"


class Histogram:
    def __init__(
        self, name: str, help_: str, labelnames: Sequence[str] = (), buckets: Sequence[float] = DEFAULT_BUCKETS
    ) -> None:
        self.name, self.help, self.labelnames = name, help_, tuple(labelnames)
        self.buckets = tuple(sorted(buckets))
        self._v: dict[Labels, tuple[list[int], float, int]] = {}
        self._lock = threading.Lock()

    def observe(self, value: float, **labels: str) -> None:
        key = tuple((n, str(labels[n])) for n in self.labelnames)
        with self._lock:
            counts, total, n = self._v.get(key, ([0] * len(self.buckets), 0.0, 0))
            for i, b in enumerate(self.buckets):
                if value <= b:
                    counts[i] += 1
            self._v[key] = (counts, total + value, n + 1)

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} histogram"
        with self._lock:
            items = sorted((k, (list(c), s, n)) for k, (c, s, n) in self._v.items())
        for k, (counts, total, n) in items:
            for b, c in zip(self.buckets, counts, strict=True):
                yield f"{self.name}_bucket{_labels((*k, ('le', _num(b))))} {c}"
            yield f"{self.name}_bucket{_labels((*k, ('le', '+Inf')))} {n}"
            yield f"{self.name}_sum{_labels(k)} {_num(total)}"
            yield f"{self.name}_count{_labels(k)} {n}"


class Registry:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self._items: list[Counter | Histogram] = []
        self.requests = self.counter("http_requests_total", "HTTP requests answered", ("route", "method", "status"))
        self.latency = self.histogram("http_request_seconds", "Time to answer an HTTP request", ("route", "method"))
        self.rate_limited = self.counter("rate_limited_total", "Requests refused by the rate limit", ("by",))
        self.errors = self.counter("errors_total", "Requests that ended in an internal error")
        self._items.append(Gauge("qedra_build_info", "QEDRA version", lambda: 1.0, (("version", __version__),)))

    def counter(self, name: str, help_: str, labelnames: Sequence[str] = ()) -> Counter:
        c = Counter(f"{self.prefix}_{name}", help_, labelnames)
        self._items.append(c)
        return c

    def histogram(self, name: str, help_: str, labelnames: Sequence[str] = ()) -> Histogram:
        h = Histogram(f"{self.prefix}_{name}", help_, labelnames)
        self._items.append(h)
        return h

    def gauge(self, name: str, help_: str, read: Callable[[], float]) -> Gauge:
        g = Gauge(f"{self.prefix}_{name}", help_, read)
        self._items.append(g)
        return g

    def render(self) -> str:
        return "\n".join(line for item in self._items for line in item.render()) + "\n"


def instrument(app: FastAPI, reg: Registry, token: str | None = None) -> None:
    """Count and time every request, and serve ``GET /metrics`` behind ``token`` (default: QEDRA_METRICS_TOKEN).
    Call it after every other middleware is added, so the timing covers them (rate-limited answers included)."""
    want = os.environ.get("QEDRA_METRICS_TOKEN") if token is None else token
    if want is not None and len(want) < 16:
        raise ValueError("QEDRA_METRICS_TOKEN must be at least 16 characters")

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request) -> Response:
        got = request.headers.get("authorization", "")
        if not want:
            return PlainTextResponse("not found", status_code=404)
        if not hmac.compare_digest(got.encode(), f"Bearer {want}".encode()):
            return PlainTextResponse("unauthorized", status_code=401)
        return PlainTextResponse(reg.render(), media_type="text/plain; version=0.0.4")

    @app.middleware("http")
    async def _measure(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", None) or "unmatched"
            if path != "/metrics":
                reg.requests.inc(route=path, method=request.method, status=str(status))
                reg.latency.observe(time.perf_counter() - start, route=path, method=request.method)
                if status == 429:
                    reg.rate_limited.inc(by="request")
                if status >= 500:
                    reg.errors.inc()
