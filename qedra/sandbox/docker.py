"""Sandboxed execution of untrusted code (rule 9).

Every container started through this module:

* has **no network** (``--network none``), or is attached to an ``--internal`` Docker network that has no route
  out and holds only a local fork node (:class:`ForkNetwork`, used from M8). Host networking is impossible to request.
* mounts the analysed source **read-only**, runs with a read-only root filesystem plus a size-limited ``/tmp``
  tmpfs and an explicit writable output directory,
* drops all Linux capabilities, sets ``no-new-privileges``, runs as an unprivileged UID,
* is limited in CPU, memory (no swap) and process count, and is killed at a wall-clock timeout.

The argv is built by :func:`build_docker_argv`, a pure function, so the policy itself is unit-tested; the
integration tests in ``tests/integration/test_sandbox.py`` then prove the running container really is isolated.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$")
UNPRIVILEGED_UID = "65534:65534"  # nobody:nogroup


class SandboxError(RuntimeError):
    pass


@dataclass(frozen=True)
class ForkNetwork:
    """An ``--internal`` Docker network: containers on it can reach each other but nothing outside."""

    name: str

    def __post_init__(self) -> None:
        if not _NAME_RE.match(self.name) or self.name in {"host", "bridge", "none", "default"}:
            raise SandboxError(f"invalid fork network name {self.name!r}")


@dataclass(frozen=True)
class SandboxSpec:
    image: str
    command: tuple[str, ...]
    source_dir: Path | None = None  # mounted read-only at /src
    output_dir: Path | None = None  # mounted read-write at /out
    workdir: str = "/src"
    cpus: float = 1.0  # CPU share, not money
    memory_mb: int = 1024
    pids_limit: int = 256
    tmpfs_mb: int = 256
    timeout_s: float = 300.0
    network: ForkNetwork | None = None  # None => --network none
    entrypoint: str | None = None  # override the image ENTRYPOINT (e.g. "forge" in the analyser image)
    env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.cpus <= 0 or self.memory_mb <= 0 or self.pids_limit <= 0 or self.timeout_s <= 0:
            raise SandboxError("resource limits must be positive")
        for k in self.env:
            if not re.match(r"^[A-Z_][A-Z0-9_]*$", k):
                raise SandboxError(f"invalid env var name {k!r}")


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    seconds: float
    container_name: str


def build_docker_argv(spec: SandboxSpec, container_name: str) -> list[str]:
    """Build the ``docker run`` argv. The isolation flags are not configurable by callers."""
    if not _NAME_RE.match(container_name):
        raise SandboxError(f"invalid container name {container_name!r}")
    argv = [
        "docker",
        "run",
        "--rm",
        "--name",
        container_name,
        "--network",
        spec.network.name if spec.network else "none",
        "--read-only",
        "--tmpfs",
        f"/tmp:rw,nosuid,nodev,size={spec.tmpfs_mb}m",  # noqa: S108 - container-internal tmpfs
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        UNPRIVILEGED_UID,
        "--cpus",
        str(spec.cpus),
        "--memory",
        f"{spec.memory_mb}m",
        "--memory-swap",
        f"{spec.memory_mb}m",
        "--pids-limit",
        str(spec.pids_limit),
        "--ipc",
        "none",
        "--workdir",
        spec.workdir,
        "--env",
        "HOME=/tmp",
    ]
    if spec.source_dir is not None:
        argv += ["--mount", f"type=bind,src={spec.source_dir.resolve()},dst=/src,readonly"]
    if spec.output_dir is not None:
        argv += ["--mount", f"type=bind,src={spec.output_dir.resolve()},dst=/out"]
    for k, v in sorted(spec.env.items()):
        argv += ["--env", f"{k}={v}"]
    if spec.entrypoint is not None:
        argv += ["--entrypoint", spec.entrypoint]
    argv.append(spec.image)
    argv += list(spec.command)
    return argv


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        r = subprocess.run(["docker", "info"], capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def run(spec: SandboxSpec) -> SandboxResult:
    """Run ``spec`` in the sandbox. On timeout the container is killed and ``timed_out`` is True.

    A source directory made by :func:`stage_source` is deleted when the run ends, whatever its outcome.
    """
    try:
        return _run(spec)
    finally:
        if spec.source_dir in _STAGED:
            _STAGED.discard(spec.source_dir)
            remove_tree(spec.source_dir.parent)


def _run(spec: SandboxSpec) -> SandboxResult:
    if spec.network is not None:
        _assert_internal(spec.network)
    name = f"qedra-sbx-{uuid.uuid4().hex[:12]}"
    argv = build_docker_argv(spec, name)
    start = time.monotonic()
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=spec.timeout_s, check=False)
    except subprocess.TimeoutExpired as e:
        subprocess.run(["docker", "kill", name], capture_output=True, check=False, timeout=30)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False, timeout=30)
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return SandboxResult(-1, out, err, True, time.monotonic() - start, name)
    return SandboxResult(p.returncode, p.stdout, p.stderr, False, time.monotonic() - start, name)


def _assert_internal(net: ForkNetwork) -> None:
    insp = subprocess.run(
        ["docker", "network", "inspect", "-f", "{{.Internal}}", net.name],
        capture_output=True,
        text=True,
        check=False,
    )
    if insp.returncode != 0 or insp.stdout.strip() != "true":
        raise SandboxError(f"network {net.name} is missing or not --internal; refusing to run")


# Staging copies made by stage_source; run() deletes each one once its container has finished.
_STAGED: set[Path] = set()


def remove_tree(path: Path) -> None:
    """Delete a directory that sandbox runs wrote into.

    Files the unprivileged sandbox user (65534) created are not deletable by a non-root host user, so when a plain
    delete is refused the leftovers are removed by a throwaway root container that mounts only the parent folder,
    with no network. Never raises: a failed cleanup must not change an analysis result.
    """
    try:
        shutil.rmtree(path)
        return
    except FileNotFoundError:
        return
    except OSError:
        pass
    image = os.environ.get("QEDRA_ANALYSER_IMAGE", "qedra-analyser:dev")
    subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--user", "0", "--entrypoint", "rm",
         "-v", f"{path.parent.resolve()}:/w", image, "-rf", f"/w/{path.name}"],
        capture_output=True, check=False, timeout=120,
    )  # fmt: skip
    shutil.rmtree(path, ignore_errors=True)


DEFAULT_STAGE_IGNORE = (".git", "out", "cache", "node_modules", "broadcast")


def stage_source(src: Path, staging_root: Path | None = None, ignore: tuple[str, ...] = DEFAULT_STAGE_IGNORE) -> Path:
    """Copy ``src`` into a fresh staging directory the unprivileged sandbox user can read.

    The customer's original tree is never mounted. Symlinks are copied as links and never followed, so a link
    pointing outside the repository cannot pull host files into the sandbox. Setuid/setgid/sticky bits are dropped.
    Build output and VCS metadata (``ignore``) are not copied: stale artefacts must never influence an analysis.
    """
    root = Path(tempfile.mkdtemp(prefix="qedra-stage-", dir=staging_root))
    dest = root / "src"
    shutil.copytree(src, dest, symlinks=True, ignore=shutil.ignore_patterns(*ignore))
    for dirpath, dirnames, filenames in os.walk(root):
        os.chmod(dirpath, 0o755)  # noqa: S103 - sandbox user must traverse; contents are a disposable copy
        for name in [*dirnames, *filenames]:
            pth = Path(dirpath) / name
            if pth.is_symlink():
                continue
            if pth.is_file():
                mode = pth.stat().st_mode
                pth.chmod(0o755 if mode & stat.S_IXUSR else 0o644)
    _STAGED.add(dest)
    return dest


def create_fork_network(name: str) -> ForkNetwork:
    """Create an internal (no egress) network for a local fork node. Idempotent."""
    net = ForkNetwork(name)
    insp = subprocess.run(
        ["docker", "network", "inspect", "-f", "{{.Internal}}", name],
        capture_output=True,
        text=True,
        check=False,
    )
    if insp.returncode == 0:
        if insp.stdout.strip() != "true":
            raise SandboxError(f"network {name} exists and is NOT internal; refusing to use it")
        return net
    subprocess.run(["docker", "network", "create", "--internal", name], check=True, capture_output=True)
    return net
