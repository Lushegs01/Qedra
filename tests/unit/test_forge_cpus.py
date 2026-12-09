"""F-10: every forge sandbox run gets at least two CPUs (forge 1.10.1 deadlocks below that)."""

from pathlib import Path

import pytest

from qedra.adapters.evm_code import foundry
from qedra.bench import reproduce
from qedra.bench.schema import load_contract_case
from qedra.sandbox.docker import SandboxResult, SandboxSpec

CASE = Path(__file__).resolve().parents[2] / "bench/cases/contracts/dvd-unstoppable"


class _StopError(Exception):
    pass


def _capture(seen: list[SandboxSpec]):  # type: ignore[no-untyped-def]
    def fake_run(spec: SandboxSpec) -> SandboxResult:
        seen.append(spec)
        raise _StopError

    return fake_run


def test_forge_min_cpus_is_two() -> None:
    assert foundry.FORGE_MIN_CPUS >= 2.0


def test_forge_test_requests_min_cpus(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[SandboxSpec] = []
    monkeypatch.setattr(foundry, "run", _capture(seen))
    monkeypatch.setattr(foundry, "stage_source", lambda p: p)
    with pytest.raises(_StopError):
        foundry.forge_test(tmp_path)
    assert seen[0].cpus >= foundry.FORGE_MIN_CPUS


def test_bench_reproducer_requests_min_cpus(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[SandboxSpec] = []
    monkeypatch.setattr(reproduce, "run", _capture(seen))
    monkeypatch.setattr(reproduce, "stage_source", lambda p: p)
    with pytest.raises(_StopError):
        reproduce._forge(tmp_path, load_contract_case(CASE), "img")
    assert seen[0].cpus >= foundry.FORGE_MIN_CPUS
