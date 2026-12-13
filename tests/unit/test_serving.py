"""M13 TLS: both servers serve HTTPS (TLS 1.2+) themselves, and never plaintext on a non-local address by accident."""

from __future__ import annotations

import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import warnings
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from qedra.cli import app
from qedra.serving import Listen, is_loopback, problem, uvicorn_kwargs

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "examples" / "payout-agent" / "guard.json"
CERT, KEY = Path("c.pem"), Path("k.pem")
ANY = "0.0.0.0"  # noqa: S104 - the address these tests check is refused or served over TLS


@pytest.mark.parametrize(
    ("host", "local"),
    [("127.0.0.1", True), ("127.9.9.9", True), ("::1", True), ("[::1]", True), ("localhost", True),
     (ANY, False), ("::", False), ("10.0.0.5", False), ("guard.internal", False)],
)  # fmt: skip
def test_loopback_detection(host: str, local: bool) -> None:
    assert is_loopback(host) is local


def test_listen_rules() -> None:
    assert problem(Listen("127.0.0.1", 1)) is None
    assert "refusing plaintext" in (problem(Listen(ANY, 1)) or "")
    assert problem(Listen(ANY, 1, behind_tls_proxy=True)) is None
    assert problem(Listen(ANY, 1, CERT, KEY)) is None
    assert "both" in (problem(Listen(ANY, 1, CERT, None)) or "")
    assert "both" in (problem(Listen("127.0.0.1", 1, None, KEY)) or "")
    assert "makes no sense" in (problem(Listen(ANY, 1, CERT, KEY, behind_tls_proxy=True)) or "")
    kw = uvicorn_kwargs(Listen(ANY, 1, CERT, KEY))
    assert (kw["ssl_certfile"], kw["ssl_keyfile"]) == ("c.pem", "k.pem")
    assert uvicorn_kwargs(Listen(ANY, 1, behind_tls_proxy=True))["proxy_headers"] is True
    assert "ssl_certfile" not in uvicorn_kwargs(Listen("127.0.0.1", 1))


@pytest.mark.parametrize("cmd", [["guard", "serve", "-c", str(DEMO)], ["api", "serve", "--root", str(ROOT)]])
def test_both_servers_refuse_plaintext_on_a_public_address(cmd: list[str]) -> None:
    r = CliRunner().invoke(app, [*cmd, "--host", ANY], env={"QEDRA_API_TOKEN": "x" * 32})
    assert r.exit_code == 2
    assert "refusing plaintext HTTP on 0.0.0.0" in r.output


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def cert(tmp_path: Path) -> tuple[Path, Path]:
    if shutil.which("openssl") is None:
        pytest.fail("openssl is needed to make a test certificate")
    c, k = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
         "-keyout", str(k), "-out", str(c)],
        check=True, capture_output=True,
    )  # fmt: skip
    return c, k


def test_guard_serves_https_tls12_or_newer_only(cert: tuple[Path, Path]) -> None:
    c, k = cert
    port = _free_port()
    env = {**os.environ, "QEDRA_AGENT_TOKEN": "agent-" + "a" * 20, "QEDRA_LEAD_TOKEN": "lead-" + "b" * 20}
    proc = subprocess.Popen(
        [sys.executable, "-m", "qedra.cli", "guard", "serve", "-c", str(DEMO), "--host", ANY,
         "--port", str(port), "--tls-cert", str(c), "--tls-key", str(k)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )  # fmt: skip
    try:
        base = f"https://127.0.0.1:{port}"
        ok = httpx.Client(verify=ssl.create_default_context(cafile=str(c)))
        for _ in range(100):
            try:
                r = ok.get(base + "/v1/held", headers={"Authorization": "Bearer lead-" + "b" * 20})
                break
            except httpx.ConnectError:
                if proc.poll() is not None:
                    pytest.fail(proc.stdout.read().decode() if proc.stdout else "server exited")
                time.sleep(0.1)
        else:
            pytest.fail("the HTTPS server never came up")
        assert r.status_code == 200
        assert r.json() == []
        # an unauthenticated client still gets TLS, then 401
        assert ok.get(base + "/v1/held").status_code == 401
        # plaintext HTTP to the same port does not get an answer
        with pytest.raises(httpx.HTTPError):
            httpx.get(f"http://127.0.0.1:{port}/v1/held", timeout=3)
        # a client limited to TLS 1.1 cannot connect
        old = ssl.create_default_context(cafile=str(c))
        old.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        with warnings.catch_warnings():  # TLS 1.1 is deprecated, which is the point of this check
            warnings.simplefilter("ignore", DeprecationWarning)
            old.maximum_version = ssl.TLSVersion.TLSv1_1
        with pytest.raises((httpx.ConnectError, ssl.SSLError)):
            httpx.get(base + "/v1/held", verify=old, timeout=3)
        # the negotiated protocol is 1.2 or newer
        with socket.create_connection(("127.0.0.1", port)) as raw:
            ctx = ssl.create_default_context(cafile=str(c))
            with ctx.wrap_socket(raw, server_hostname="localhost") as tls:
                assert tls.version() in {"TLSv1.2", "TLSv1.3"}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # uvicorn waits on the half-open plaintext connection
            proc.kill()
            proc.wait(timeout=10)
