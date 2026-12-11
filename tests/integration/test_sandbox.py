"""The running sandbox really is isolated (M0 gate: network-block test)."""

from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path
from typing import Any

import pytest

from qedra.sandbox.docker import SandboxSpec, create_fork_network, docker_available, run, stage_source

pytestmark = pytest.mark.sandbox
# Pinned by digest for reproducibility (DECISIONS.md D-008).
IMAGE = os.environ.get(
    "QEDRA_SANDBOX_TEST_IMAGE",
    "python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
)


@pytest.fixture(scope="module", autouse=True)
def _require_docker() -> None:
    if os.environ.get("QEDRA_SKIP_SANDBOX") == "1":
        pytest.skip("QEDRA_SKIP_SANDBOX=1 set explicitly")
    if not docker_available():
        pytest.fail("Docker is not available; sandbox tests must run (set QEDRA_SKIP_SANDBOX=1 to skip)")
    present = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False)
    if present.returncode != 0:
        subprocess.run(["docker", "pull", "-q", IMAGE], check=True, capture_output=True, timeout=600)


PROBE = textwrap.dedent(
    """
    import os, socket, sys
    ifaces = sorted(os.listdir("/sys/class/net"))
    print("IFACES", ifaces)
    results = {}
    for name, target in {"ip": ("1.1.1.1", 443), "ip2": ("8.8.8.8", 53)}.items():
        try:
            socket.create_connection(target, timeout=3).close()
            results[name] = "CONNECTED"
        except OSError as e:
            results[name] = "blocked:" + type(e).__name__
    try:
        socket.getaddrinfo("example.com", 443)
        results["dns"] = "RESOLVED"
    except OSError as e:
        results["dns"] = "blocked:" + type(e).__name__
    print("RESULTS", results)
    sys.exit(1 if any(v in ("CONNECTED", "RESOLVED") for v in results.values()) else 0)
    """
)


def test_no_network(tmp_path: Path) -> None:
    (tmp_path / "probe.py").write_text(PROBE)
    r = run(SandboxSpec(image=IMAGE, command=("python", "/src/probe.py"), source_dir=stage_source(tmp_path)))
    print(r.stdout, r.stderr)
    assert r.exit_code == 0, r.stdout + r.stderr
    # Structural positive check: the only interface is loopback, so the negative result is not vacuous.
    assert "IFACES ['lo']" in r.stdout
    assert "CONNECTED" not in r.stdout
    assert "RESOLVED" not in r.stdout


def test_fork_network_has_no_egress(tmp_path: Path) -> None:
    net = create_fork_network("qedra-test-fork")
    (tmp_path / "probe.py").write_text(PROBE)
    r = run(
        SandboxSpec(image=IMAGE, command=("python", "/src/probe.py"), source_dir=stage_source(tmp_path), network=net)
    )
    print(r.stdout, r.stderr)
    assert r.exit_code == 0, r.stdout + r.stderr


def test_source_is_read_only_and_runs_unprivileged(tmp_path: Path) -> None:
    (tmp_path / "x.txt").write_text("original")
    staged = stage_source(tmp_path)
    script = (
        "import os\n"
        "print('UID', os.getuid())\n"
        "for p in ('/src/x.txt', '/etc/evil', '/usr/evil'):\n"
        "    try:\n"
        "        open(p, 'w').write('pwned'); print('WROTE', p)\n"
        "    except OSError as e:\n"
        "        print('DENIED', p, type(e).__name__)\n"
        "open('/tmp/ok', 'w').write('fine'); print('TMP_OK')\n"
    )
    r = run(SandboxSpec(image=IMAGE, command=("python", "-c", script), source_dir=staged))
    print(r.stdout, r.stderr)
    assert r.exit_code == 0
    assert "UID 65534" in r.stdout
    assert "WROTE" not in r.stdout
    assert r.stdout.count("DENIED") == 3
    assert "TMP_OK" in r.stdout
    assert (tmp_path / "x.txt").read_text() == "original"
    assert not staged.exists()  # the staging copy is deleted once its run ends


def test_staging_copy_is_deleted_even_when_the_run_fails(tmp_path: Path) -> None:
    (tmp_path / "x.txt").write_text("x")
    staged = stage_source(tmp_path)
    r = run(SandboxSpec(image=IMAGE, command=("python", "-c", "raise SystemExit(3)"), source_dir=staged))
    assert r.exit_code == 3
    assert not staged.parent.exists()


def test_stage_source_does_not_follow_symlinks(tmp_path: Path) -> None:
    secret = tmp_path / "host_secret"
    secret.write_text("TOPSECRET")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "leak").symlink_to(secret)
    staged = stage_source(repo)
    assert (staged / "leak").is_symlink()
    r = run(SandboxSpec(image=IMAGE, command=("cat", "/src/leak"), source_dir=staged))
    assert "TOPSECRET" not in r.stdout
    assert r.exit_code != 0


def test_timeout_kills() -> None:
    r = run(SandboxSpec(image=IMAGE, command=("sleep", "60"), timeout_s=3))
    assert r.timed_out
    assert r.seconds < 30
    ps = subprocess.run(
        ["docker", "ps", "-q", "--filter", f"name={r.container_name}"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert ps.stdout.strip() == ""


def test_memory_limit_enforced() -> None:
    hog = "b = bytearray(400 * 1024 * 1024); b[::4096] = b'x' * len(b[::4096]); print('SURVIVED')"
    r = run(SandboxSpec(image=IMAGE, command=("python", "-c", hog), memory_mb=128))
    assert "SURVIVED" not in r.stdout
    assert r.exit_code != 0


def test_pids_limit_enforced() -> None:
    bomb = (
        "import os, sys\n"
        "n = 0\n"
        "try:\n"
        "    for _ in range(200):\n"
        "        if os.fork() == 0:\n"
        "            import time; time.sleep(5); os._exit(0)\n"
        "        n += 1\n"
        "except OSError:\n"
        "    print('LIMITED', n); sys.exit(0)\n"
        "print('UNLIMITED', n)\n"
    )
    r = run(SandboxSpec(image=IMAGE, command=("python", "-c", bomb), pids_limit=32))
    assert "LIMITED" in r.stdout, r.stdout + r.stderr


def test_positive_control_unsandboxed_container_has_egress() -> None:
    """Shows the network-block tests are not vacuous: the same probe, outside the sandbox, does connect.

    Runs plain `docker run` on the default bridge (deliberately NOT through qedra.sandbox). If the host itself has no
    egress, the negative tests above are only structurally checked; this test says so by skipping with that reason.
    """
    probe = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 443), timeout=4).close(); print('CONNECTED')\n"
        "except OSError as e:\n"
        "    print('BLOCKED', e)\n"
    )
    r = subprocess.run(
        ["docker", "run", "--rm", IMAGE, "python", "-c", probe], capture_output=True, text=True, timeout=60, check=False
    )
    if "CONNECTED" not in r.stdout:
        pytest.skip(f"host has no direct egress; network-block tests are structural only: {r.stdout.strip()}")
    assert "CONNECTED" in r.stdout


def test_remove_tree_falls_back_to_a_root_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A non-root host user cannot delete files the sandbox user wrote; remove_tree must still clean them up."""
    import shutil  # noqa: PLC0415

    from qedra.sandbox import docker as dmod  # noqa: PLC0415

    out = tmp_path / "out"
    out.mkdir()
    out.chmod(0o777)
    r = run(SandboxSpec(image=IMAGE, command=("python", "-c", "import os; os.makedirs('/out/a/b'); "
                                              "open('/out/a/b/f', 'w').write('x')"), output_dir=out))  # fmt: skip
    assert r.exit_code == 0, r.stderr
    assert (out / "a/b/f").exists()
    real = shutil.rmtree
    calls: list[str] = []

    def refuse_first(path: Path, *a: Any, **k: Any) -> None:
        if not calls:
            calls.append("refused")
            raise PermissionError("simulated: owned by the sandbox user")
        real(path, *a, **k)

    monkeypatch.setattr("qedra.sandbox.docker.shutil.rmtree", refuse_first)
    monkeypatch.setenv("QEDRA_ANALYSER_IMAGE", IMAGE)
    dmod.remove_tree(out)
    assert calls == ["refused"]
    assert not out.exists()
