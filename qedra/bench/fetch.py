"""Fetch third-party benchmark sources at pinned commits into bench/fetched/ (gitignored; D-049).

Network is used only here, outside the sandbox. The superproject commit is pinned; submodule commits are read from
its tree (git gitlinks), so they are pinned transitively and verified after checkout.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FETCHED = ROOT / "bench" / "fetched"


@dataclass(frozen=True)
class PinnedSource:
    name: str
    url: str
    commit: str
    exclude_submodules: tuple[str, ...] = ()


DVD = PinnedSource(
    name="dvd",
    url="https://github.com/theredguild/damn-vulnerable-defi",
    commit="64fddf9f96de2782f8868898d68673acb295119c",  # v4.1.0, bench/LICENSES.md row 1
)
SOURCES = {DVD.name: DVD}


class FetchError(RuntimeError):
    pass


def _git(*args: str, cwd: Path) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603, S607
    if r.returncode:
        raise FetchError(f"git {' '.join(args)} failed in {cwd}: {r.stderr.strip()[-400:]}")
    return r.stdout.strip()


def _checkout(dest: Path, url: str, commit: str) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    _git("init", "-q", cwd=dest)
    _git("fetch", "-q", "--depth", "1", url, commit, cwd=dest)
    _git("checkout", "-q", "FETCH_HEAD", cwd=dest)
    got = _git("rev-parse", "HEAD", cwd=dest)
    if got != commit:
        raise FetchError(f"{url}: got {got}, pinned {commit}")


def _submodules(dest: Path) -> list[tuple[str, str, str]]:
    if not (dest / ".gitmodules").exists():
        return []
    paths = _git("config", "-f", ".gitmodules", "--get-regexp", r"submodule\..*\.path", cwd=dest).splitlines()
    out = []
    for line in paths:
        key, path = line.split(maxsplit=1)
        url = _git("config", "-f", ".gitmodules", key.removesuffix(".path") + ".url", cwd=dest)
        sha = _git("ls-tree", "HEAD", path, cwd=dest).split()[2]  # gitlink pinned by the superproject commit
        out.append((path, url, sha))
    return out


def is_fetched(src: PinnedSource, base: Path = FETCHED) -> bool:
    dest = base / src.name
    return (dest / ".qedra-fetched").read_text().strip() == src.commit if (dest / ".qedra-fetched").exists() else False


def fetch(src: PinnedSource, base: Path = FETCHED) -> Path:
    """Fetch ``src`` and its submodules at their pinned commits; idempotent."""
    dest = base / src.name
    if is_fetched(src, base):
        return dest
    _checkout(dest, src.url, src.commit)
    for path, url, sha in _submodules(dest):
        if path in src.exclude_submodules:
            continue
        _checkout(dest / path, url, sha)
    (dest / ".qedra-fetched").write_text(src.commit + "\n")
    return dest
