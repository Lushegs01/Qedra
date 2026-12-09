"""Third-party code never reaches git history unvetted (D-023). Also run by scripts/hooks/pre-push."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SIGN_OFF = "Owner sign-off: APPROVED"
BENCH_ALWAYS_ALLOWED = {"bench/README.md", "bench/LICENSES.md", "bench/.gitkeep"}


def _committable(prefix: str) -> list[str]:
    """Files git would track under ``prefix``: tracked plus untracked-but-not-ignored."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", prefix],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in out.stdout.splitlines() if (ROOT / line).exists()]


def test_bench_requires_signed_licence_manifest() -> None:
    extra = [f for f in _committable("bench") if f not in BENCH_ALWAYS_ALLOWED]
    if not extra:
        return
    manifest = ROOT / "bench" / "LICENSES.md"
    assert manifest.exists(), f"bench/ has files but no bench/LICENSES.md: {extra[:5]}"
    assert SIGN_OFF in manifest.read_text(), f"bench/LICENSES.md lacks '{SIGN_OFF}'; files: {extra[:5]}"


def test_fetched_and_vendored_code_is_ignored() -> None:
    assert not [f for f in _committable("bench") if f.startswith("bench/fetched/")]
    vendored = [f for f in _committable("spikes") if "/lib/" in f or "/node_modules/" in f]
    assert not vendored, f"vendored third-party code under spikes/ would be committed: {vendored[:5]}"


def test_no_secrets_files_committable() -> None:
    bad = [f for f in _committable(".") if Path(f).name.startswith(".env")]
    assert not bad, bad
