"""M1 Slither + solc-select spike, pinned as tests (spikes/toolchain-slither.md). Runs Slither in the sandbox."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE
from qedra.adapters.evm_code.slither import (
    SLITHER_VENV,
    ContractFacts,
    DetectorResult,
    SlitherOutputError,
    check_upgradeability,
    slither_detect,
    slither_env,
    slither_facts,
)
from qedra.sandbox.docker import SandboxResult, SandboxSpec, run, stage_source

pytestmark = pytest.mark.toolchain
PROJECT = Path(__file__).parents[2] / "spikes" / "toolchain"


@pytest.fixture(scope="module", autouse=True)
def _image() -> None:
    if os.environ.get("QEDRA_SKIP_TOOLCHAIN") == "1":
        pytest.skip("QEDRA_SKIP_TOOLCHAIN=1 set explicitly")
    if subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing")


@pytest.fixture(scope="module")
def detectors() -> tuple[DetectorResult, ...]:
    return slither_detect(PROJECT)


@pytest.fixture(scope="module")
def facts() -> dict[str, ContractFacts]:
    return slither_facts(PROJECT)


def _in(results: tuple[DetectorResult, ...], prefix: str) -> set[str]:
    return {r.check for r in results if r.first_location and r.first_location.file.startswith(prefix)}


def test_runs_in_sandbox_and_reports(detectors: tuple[DetectorResult, ...]) -> None:
    assert {"uninitialized-state", "reentrancy-no-eth", "assembly"} <= {r.check for r in detectors}


def test_semantic_bugs_not_detected(detectors: tuple[DetectorResult, ...]) -> None:
    # S-4: none of the deliberate semantic bugs is reported, so "no Slither finding" can never mean safe.
    # S2 share inflation / S4 double credit / S5 overload pause bypass: no detector result names them.
    s4 = _in(detectors, "src/S4_")
    assert s4 <= {"assembly", "costly-loop", "solc-version"}
    s5 = _in(detectors, "src/S5_")
    assert s5 <= {"low-level-calls", "immutable-states", "solc-version"}
    s2 = _in(detectors, "src/S2_")
    assert not any("inflat" in r.description.lower() or "donat" in r.description.lower() for r in detectors), s2
    # S-5: the storage-layout collision is not reported by plain `slither` either
    assert not any("collision" in r.description.lower() or r.check.startswith("order-vars") for r in detectors)


def test_context_false_positive(detectors: tuple[DetectorResult, ...]) -> None:
    # S-6: High-impact "uninitialized-state" on CounterV2.owner, which is set through proxy storage. A lead, not a bug.
    hit = [r for r in detectors if r.check == "uninitialized-state"]
    assert hit
    assert hit[0].impact == "High"
    assert any("CounterV2" in n or n == "owner" for n in hit[0].element_names)


def test_assembly_storage_invisible_but_flagged(facts: dict[str, ContractFacts]) -> None:
    s4 = facts["AssemblyLoops"]
    dist = s4.function("distribute(address[],uint256)")
    assert dist.state_written == frozenset({"totalCredited"})  # S-1: balance slots written via sstore are missing
    assert {"sstore", "sload"} <= dist.yul_builtins
    assert not dist.facts_complete
    bal = s4.function("balanceOf(address)")
    assert bal.state_read == frozenset()
    assert not bal.facts_complete


def test_proxy_delegatecall_and_constant_slot(facts: dict[str, ContractFacts]) -> None:
    p = facts["MiniProxy"]
    fb = p.function("fallback()")
    assert fb.low_level_calls == frozenset()
    assert "delegatecall" in fb.yul_builtins
    up = p.function("upgradeTo(address)")
    # S-3: reported as a write to a *constant*, and no sstore builtin is emitted; only reaches_assembly catches it
    assert up.state_written == frozenset({"IMPL_SLOT"})
    assert up.yul_builtins == frozenset()
    assert up.reaches_assembly
    assert not up.facts_complete


def test_inheritance_and_overloads_resolved(facts: dict[str, ContractFacts]) -> None:
    v = facts["OverloadVault"]
    assert v.linearization == ("OverloadVault", "Base", "Fees", "Pausable", "Owned")  # S-7 positive control
    assert v.function("feeBps()").declared_in == "Base"
    assert v.function("feeBps()").internal_calls == frozenset({"Fees.feeBps()"})  # super resolves along C3
    # the overload guard asymmetry is visible as a fact (useful to M5 templates), though no detector reports it
    assert "paused" in v.function("withdraw(uint256)").condition_state_read
    assert "paused" not in v.function("withdraw(uint256,address)").condition_state_read


def test_upgradeability_needs_explicit_pairing() -> None:
    rep = check_upgradeability(PROJECT, "CounterV1", new_contract="CounterV2")
    assert "order-vars-contracts" in rep.checks()  # S-5: found only with the pair named
    rep = check_upgradeability(PROJECT, "CounterV1", proxy="MiniProxy")
    assert "order-vars-contracts" not in rep.checks()
    # the uninitialised implementation is only an informational "needs to be initialized" note
    assert "initialize-target" in rep.checks()
    with pytest.raises(ValueError, match="pairing"):
        check_upgradeability(PROJECT, "CounterV1")


def test_compile_error_is_unknown_not_clean(tmp_path: Path) -> None:
    proj = tmp_path / "p"
    shutil.copytree(PROJECT, proj, ignore=shutil.ignore_patterns("out", "cache", "test", "script"))
    (proj / "src" / "Broken.sol").write_text("pragma solidity ^0.8.20;\ncontract Broken { function f( }\n")
    with pytest.raises(SlitherOutputError):
        slither_detect(proj)


def test_solc_select_never_downloads() -> None:
    # S-8: an uninstalled version fails offline instead of fetching; installed versions resolve with no network.
    def solc(version: str) -> SandboxResult:
        return run(
            SandboxSpec(
                image=ANALYSER_IMAGE,
                entrypoint=f"{SLITHER_VENV}/bin/solc",
                command=("--version",),
                source_dir=stage_source(PROJECT),
                env={**slither_env("0.8.39"), "SOLC_VERSION": version},
                timeout_s=120,
            )
        )

    ok = solc("0.8.20")
    assert ok.exit_code == 0
    assert "0.8.20+commit.a1b79de6" in ok.stdout
    bad = solc("0.8.30")
    assert bad.exit_code != 0
    assert "not installed" in bad.stderr
