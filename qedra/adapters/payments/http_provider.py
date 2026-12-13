"""The HTTP failure rules every real payout adapter shares (M10).

What a failure means decides what Guard may do next (provider.py):

* the request never reached the provider (connection refused, connect timeout), or the provider refused it before
  processing (401/403, 429, any 5xx on a read): ``ProviderUnavailableError``;
* the provider answered a 4xx or a body that says the call failed: ``ProviderRejectedError`` (nothing moved);
* a money-moving call may have been processed and we cannot tell (read timeout, dropped connection, 5xx, an
  unreadable or incomplete answer): ``ProviderTimeoutError``. The only safe follow-up is a status query, or a retry
  with the same reference.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from .provider import ProviderRejectedError, ProviderTimeoutError, ProviderUnavailableError


def call_json(
    client: httpx.Client,
    name: str,
    method: str,
    path: str,
    *,
    headers: dict[str, str],
    succeeded: Callable[[dict[str, Any]], bool],
    money_moving: bool = False,
    **kw: Any,
) -> dict[str, Any]:
    """The decoded JSON body of a successful call; every failure raised as one of the three provider errors."""

    def unknown(why: str) -> Exception:
        return (
            ProviderTimeoutError(f"{name}: {why}: outcome unknown")
            if money_moving
            else ProviderUnavailableError(f"{name}: {why}")
        )

    try:
        r = client.request(method, path, headers=headers, **kw)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
        raise ProviderUnavailableError(f"{name} unreachable: {type(e).__name__}") from e
    except httpx.HTTPError as e:  # sent, answer lost: it may have been processed
        raise unknown(type(e).__name__) from e
    if r.status_code >= 500:
        raise unknown(f"HTTP {r.status_code}")
    try:
        body = r.json()
    except ValueError as e:
        if r.status_code in {401, 403, 429}:
            raise ProviderUnavailableError(f"{name} HTTP {r.status_code}") from e
        raise unknown(f"HTTP {r.status_code}, unreadable answer") from e
    if not isinstance(body, dict):
        raise unknown(f"HTTP {r.status_code}, unexpected answer")
    if r.status_code in {401, 403, 429}:
        raise ProviderUnavailableError(f"{name} HTTP {r.status_code}: {str(body.get('message', ''))[:200]}")
    if r.status_code >= 400 or not succeeded(body):
        code = body.get("code")
        raise ProviderRejectedError(
            code if isinstance(code, str) and code else f"http_{r.status_code}", str(body.get("message", ""))[:300]
        )
    if not isinstance(body.get("data"), (dict, list)):
        raise unknown("answer without data")
    return body
