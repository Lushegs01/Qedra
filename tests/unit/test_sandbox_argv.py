"""The sandbox argv policy, tested without Docker."""

from __future__ import annotations

from pathlib import Path

import pytest

from qedra.sandbox.docker import ForkNetwork, SandboxError, SandboxSpec, build_docker_argv


def _flag(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == flag]


def test_isolation_flags_always_present(tmp_path: Path) -> None:
    argv = build_docker_argv(SandboxSpec(image="img", command=("true",), source_dir=tmp_path), "qedra-x")
    assert _flag(argv, "--network") == ["none"]
    assert "--read-only" in argv
    assert _flag(argv, "--cap-drop") == ["ALL"]
    assert _flag(argv, "--security-opt") == ["no-new-privileges"]
    assert _flag(argv, "--user") == ["65534:65534"]
    assert _flag(argv, "--memory") == _flag(argv, "--memory-swap")
    mounts = _flag(argv, "--mount")
    assert mounts == [f"type=bind,src={tmp_path.resolve()},dst=/src,readonly"]
    assert "--privileged" not in argv
    assert not any(a.startswith("--network=") for a in argv)


def test_fork_network_cannot_be_host() -> None:
    for bad in ("host", "bridge", "none", "default", "bad name"):
        with pytest.raises(SandboxError):
            ForkNetwork(bad)
    argv = build_docker_argv(SandboxSpec(image="img", command=("true",), network=ForkNetwork("qedra-fork")), "qedra-x")
    assert _flag(argv, "--network") == ["qedra-fork"]


def test_bad_inputs_rejected() -> None:
    with pytest.raises(SandboxError):
        SandboxSpec(image="img", command=(), memory_mb=0)
    with pytest.raises(SandboxError):
        SandboxSpec(image="img", command=(), env={"bad-name": "x"})
    with pytest.raises(SandboxError):
        build_docker_argv(SandboxSpec(image="img", command=()), "x; rm -rf /")
