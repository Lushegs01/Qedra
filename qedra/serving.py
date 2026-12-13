"""How QEDRA's HTTP services listen: TLS, and never plaintext on a non-local address by accident.

``qedra guard serve`` and ``qedra api serve`` carry bearer tokens and payment data. They serve TLS themselves
(``--tls-cert``/``--tls-key``, TLS 1.2 or newer), or bind to a loopback address, or the operator states explicitly
that a TLS-terminating proxy sits in front (``--behind-tls-proxy``). Anything else refuses to start.
See docs/DEPLOYMENT.md.
"""

from __future__ import annotations

import ipaddress
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import uvicorn


@dataclass(frozen=True)
class Listen:
    host: str
    port: int
    tls_cert: Path | None = None
    tls_key: Path | None = None
    behind_tls_proxy: bool = False


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False  # a hostname other than localhost may resolve anywhere: treat it as non-local


def problem(listen: Listen) -> str | None:
    """Why this listen configuration is refused, or None if it is acceptable."""
    if (listen.tls_cert is None) != (listen.tls_key is None):
        return "give both --tls-cert and --tls-key, or neither"
    if listen.tls_cert is not None and listen.behind_tls_proxy:
        return "--behind-tls-proxy is for plaintext behind a TLS terminator; it makes no sense with --tls-cert"
    if listen.tls_cert is None and not listen.behind_tls_proxy and not is_loopback(listen.host):
        return (
            f"refusing plaintext HTTP on {listen.host}: bearer tokens and payment data would cross the network "
            "unencrypted. Use --tls-cert/--tls-key, bind to 127.0.0.1, or pass --behind-tls-proxy if a "
            "TLS-terminating proxy is the only thing that can reach this port (docs/DEPLOYMENT.md)"
        )
    return None


def tls12_context(_config: uvicorn.Config, default: Callable[[], ssl.SSLContext]) -> ssl.SSLContext:
    ctx = default()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def uvicorn_kwargs(listen: Listen) -> dict[str, Any]:
    kw: dict[str, Any] = {"host": listen.host, "port": listen.port, "log_level": "warning"}
    if listen.tls_cert is not None:
        kw |= {
            "ssl_certfile": str(listen.tls_cert),
            "ssl_keyfile": str(listen.tls_key),
            "ssl_context_factory": tls12_context,
        }
    if listen.behind_tls_proxy:
        kw |= {"proxy_headers": True}
    return kw
