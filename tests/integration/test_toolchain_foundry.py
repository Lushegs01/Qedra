"""M1 Foundry spike, pinned as tests: every finding in spikes/toolchain-foundry.md is asserted here.

Runs the analyser image in the sandbox (no network, read-only staged source). Fails (never skips) if the image is
missing, unless QEDRA_SKIP_TOOLCHAIN=1 is set explicitly.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from qedra.adapters.evm_code.foundry import (
    ANALYSER_IMAGE,
    FOUNDRY_SANDBOX_ENV,
    ForgeKind,
    ForgeRun,
    ForgeStatus,
    forge_test,
)
from qedra.sandbox.docker import SandboxSpec, run, stage_source

pytestmark = pytest.mark.toolchain
PROJECT = Path(__file__).parents[2] / "spikes" / "toolchain"


@pytest.fixture(scope="module")
def suite() -> ForgeRun:
    if os.environ.get("QEDRA_SKIP_TOOLCHAIN") == "1":
        pytest.skip("QEDRA_SKIP_TOOLCHAIN=1 set explicitly")
    probe = subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False)
    if probe.returncode != 0:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing; build docker/analyser.Dockerfile first")
    return forge_test(PROJECT)


def test_all_five_samples_compile_and_run(suite: ForgeRun) -> None:
    suites = {o.suite.split(":")[1] for o in suite.outcomes}
    assert suites == {"S1Test", "S2Test", "S3Test", "S4Test", "S5Test"}
    assert "Read-only file system" not in suite.sandbox.stderr  # every forge write path is redirected


def test_s1_baseline_passes(suite: ForgeRun) -> None:
    inv = suite.by_name("invariant_supply_equals_sum_of_balances")
    assert inv.status is ForgeStatus.SUCCESS
    assert inv.kind is ForgeKind.INVARIANT


def test_s2_invariant_finds_rounding_symptom_not_profit(suite: ForgeRun) -> None:
    """LIMIT F-3: unguided invariant fuzzing hits the zero-share symptom, but shows no attacker profit."""
    inv = suite.by_name("invariant_no_zero_share_deposit")
    assert inv.status is ForgeStatus.FAILURE
    assert inv.counterexample is not None
    seq = inv.counterexample["Sequence"]
    names = [c["func_name"] for c in seq]
    assert sorted(names) == ["deposit", "deposit", "donate"]  # the inflation mechanism, minimal length 3
    assert names[-1] == "deposit"
    actors = {c["raw_args"].split(",")[0] for c in seq}  # handler arg 0 selects the actor
    assert actors == {"0"}  # one actor: self-griefing, not a profitable attack
    assert suite.by_name("test_QEDRA_share_inflation").status is ForgeStatus.SUCCESS  # explicit PoC shows profit


def test_s3_proxy_and_storage_collision(suite: ForgeRun) -> None:
    for t in ("test_delegatecall_roundtrip", "test_only_admin_upgrades", "test_QEDRA_upgrade_storage_collision"):
        assert suite.by_name(t).status is ForgeStatus.SUCCESS, t
    assert suite.by_name("test_QEDRA_implementation_uninitialized").status is ForgeStatus.SUCCESS


def test_s4_bound_trap(suite: ForgeRun) -> None:
    """LIMIT F-1: the same property passes when the input bound (5) is below the bug's depth (6)."""
    full = suite.by_name("testFuzz_distribute_conserves")
    assert full.status is ForgeStatus.FAILURE
    assert full.reason == "assertion failed: 7 != 6"
    bounded = suite.by_name("testFuzz_distribute_conserves_upto5")
    assert bounded.status is ForgeStatus.SUCCESS  # a PASS that must never be reported as unbounded PROVEN


def test_s5_overload_bypass_found(suite: ForgeRun) -> None:
    fz = suite.by_name("testFuzz_paused_means_no_withdrawal")
    assert fz.status is ForgeStatus.FAILURE
    assert fz.counterexample is not None
    assert fz.counterexample["Single"]["calldata"].startswith("0x7f265a14")  # selector of withdraw(uint256,bool)
    assert suite.by_name("test_linearization_fee").status is ForgeStatus.SUCCESS


def test_runs_are_deterministic_with_fixed_seed(suite: ForgeRun) -> None:
    """LIMIT F-4: no failure replay across fresh sandboxes, so determinism rests on the seed alone."""
    again = forge_test(PROJECT, match_path="test/S4.t.sol")
    first = {o.name: (o.status, o.reason) for o in suite.outcomes if o.suite.endswith("S4Test")}
    assert {o.name: (o.status, o.reason) for o in again.outcomes} == first


def _seq(run_: ForgeRun) -> list[tuple[str, str]]:
    cx = run_.by_name("invariant_no_zero_share_deposit").counterexample
    assert cx is not None
    return [(c["func_name"], c["raw_args"]) for c in cx["Sequence"]]


def test_invariant_counterexample_depends_on_test_selection(suite: ForgeRun) -> None:
    """LIMIT F-4b: same seed + same selection => identical sequence; a different selection may find a different one.
    Evidence must therefore record forge version, seed AND match filters to be replayable."""
    a = forge_test(PROJECT, match_path="test/S2.t.sol")
    b = forge_test(PROJECT, match_path="test/S2.t.sol")
    assert _seq(a) == _seq(b)
    assert _seq(a) != _seq(suite)  # observed with forge 1.10.1; if this flips, re-check TOOLCHAIN_LIMITS F-4b


def test_fork_pinning_vs_drift() -> None:
    """LIMIT F-5: an unpinned fork silently follows the chain; a pinned fork does not. Offline (two anvils)."""
    r = run(
        SandboxSpec(
            image=ANALYSER_IMAGE,
            entrypoint="bash",
            command=("script/fork_drift.sh",),
            source_dir=stage_source(PROJECT),
            env=FOUNDRY_SANDBOX_ENV,
            memory_mb=2048,
            tmpfs_mb=512,
            timeout_s=180,
        )
    )
    assert r.exit_code == 0, r.stderr[-2000:]
    assert "pinned_block=2 balance_at_N=100" in r.stdout
    assert "upstream_now=1000 pinned_fork=100 unpinned_fork=1000" in r.stdout
