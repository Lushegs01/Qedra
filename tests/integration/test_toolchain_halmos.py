"""M1 Halmos spike, pinned as tests (spikes/toolchain-halmos.md). Runs halmos in the sandbox."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE
from qedra.adapters.evm_code.halmos import (
    HALMOS_BIN,
    HALMOS_SANDBOX_ENV,
    HalmosConfig,
    HalmosExit,
    HalmosRun,
    halmos_scope,
    halmos_test,
)
from qedra.core.models.scope import BugRequirement
from qedra.sandbox.docker import SandboxSpec, run, stage_source

pytestmark = pytest.mark.toolchain
PROJECT = Path(__file__).parents[2] / "spikes" / "toolchain"
S4_BUG = BugRequirement(loop_iterations=6, min_dynamic_array_length=6)


@pytest.fixture(scope="module", autouse=True)
def _image() -> None:
    if os.environ.get("QEDRA_SKIP_TOOLCHAIN") == "1":
        pytest.skip("QEDRA_SKIP_TOOLCHAIN=1 set explicitly")
    if subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing")


@pytest.fixture(scope="module")
def default_run() -> HalmosRun:
    return halmos_test(PROJECT, HalmosConfig(), match_contract="^H[1-5]$")


def test_correct_contract_passes(default_run: HalmosRun) -> None:
    for t in ("check_transfer_conserves", "check_transferFrom_respects_allowance", "check_only_admin_upgrades"):
        assert default_run.by_name(t).exit is HalmosExit.PASS, t


def test_bugs_found_with_valid_models(default_run: HalmosRun) -> None:
    for t in (
        "check_second_deposit_mints_shares",
        "check_owner_survives_upgrade",
        "check_paused_blocks_all_withdrawals",
    ):
        o = default_run.by_name(t)
        assert o.exit is HalmosExit.COUNTEREXAMPLE, t
        assert o.valid_models, t


def test_unsupported_shapes_are_errors_not_passes(default_run: HalmosRun) -> None:
    """H-5, H-6: symbolic-size memory arrays get STUCK; a symbolic delegatecall target crashes halmos."""
    assert default_run.by_name("check_distribute_conserves").exit is HalmosExit.STUCK
    assert default_run.by_name("check_delegate_to_symbolic_impl").exit is HalmosExit.EXCEPTION


def test_bound_trap_default_lengths(default_run: HalmosRun) -> None:
    """H-2: default array lengths (0,1,2) PASS the S4 property; the derived scope must exclude the bug."""
    o = default_run.by_name("check_distribute_conserves_symarray")
    assert o.exit is HalmosExit.PASS
    assert not halmos_scope(default_run.config, o).covers(S4_BUG)


def test_bound_trap_partial_loop_pass() -> None:
    """H-1: --loop 4 with lengths {2,6}: halmos says PASS (exit 0) and silently drops the length-6 paths."""
    cfg = HalmosConfig(loop=4, array_lengths={"r": (2, 6)})
    r = halmos_test(PROJECT, cfg, match_contract="^H4$", function="check_distribute_conserves_symarray")
    o = r.by_name("check_distribute_conserves_symarray")
    assert o.exit is HalmosExit.PASS
    assert o.loop_bound_hit
    assert not halmos_scope(cfg, o).covers(S4_BUG)


def test_sufficient_bounds_find_s4_bug() -> None:
    cfg = HalmosConfig(loop=8, array_lengths={"r": (6,)})
    r = halmos_test(PROJECT, cfg, match_contract="^H4$", function="check_distribute_conserves_symarray")
    o = r.by_name("check_distribute_conserves_symarray")
    assert o.exit is HalmosExit.COUNTEREXAMPLE
    assert o.valid_models


def test_all_paths_bounded_is_error_not_pass() -> None:
    """When EVERY path exceeds the loop bound halmos reports an error, not PASS."""
    cfg = HalmosConfig(loop=4, array_lengths={"r": (6,)})
    r = halmos_test(PROJECT, cfg, match_contract="^H4$", function="check_distribute_conserves_symarray")
    assert r.by_name("check_distribute_conserves_symarray").exit is not HalmosExit.PASS


def test_project_halmos_toml_is_ignored(tmp_path: Path) -> None:
    """H-4: a hostile halmos.toml asking for --loop 1 must not change the bounds QEDRA ran with."""
    import shutil  # noqa: PLC0415

    proj = tmp_path / "p"
    shutil.copytree(PROJECT, proj, ignore=shutil.ignore_patterns("out", "cache"))
    (proj / "halmos.toml").write_text("[global]\nloop = 1\ndefault-array-lengths = '0'\n")
    cfg = HalmosConfig(loop=8, array_lengths={"r": (6,)})
    r = halmos_test(proj, cfg, match_contract="^H4$", function="check_distribute_conserves_symarray")
    assert r.by_name("check_distribute_conserves_symarray").exit is HalmosExit.COUNTEREXAMPLE

    # Negative control: raw halmos with the project's halmos.toml honoured really does lose the bug,
    # so the file is live and the runner's explicit --config/flags are what neutralise it.
    raw = run(
        SandboxSpec(
            image=ANALYSER_IMAGE,
            entrypoint=HALMOS_BIN,
            command=(
                "--root",
                "/src",
                "--forge-build-out",
                "/tmp/out",  # noqa: S108 - container tmpfs
                "--match-contract",
                "^H4$",
                "--function",
                "check_distribute_conserves_symarray",
            ),
            source_dir=stage_source(proj),
            env=HALMOS_SANDBOX_ENV,
            memory_mb=4096,
            tmpfs_mb=1024,
            timeout_s=600,
        )
    )
    assert "Counterexample" not in raw.stdout, raw.stdout[-1500:]
    assert "[PASS]" in raw.stdout, raw.stdout[-1500:]  # the hostile config produces a (bounded) PASS


def test_makeaddr_is_symbolic_under_halmos() -> None:
    """H-12 (M5): makeAddr/vm.addr results are unconstrained symbols, so Verify classifies accounts by type."""
    o = halmos_test(PROJECT, HalmosConfig(), match_contract="H6").by_name("check_makeaddr_is_not_concrete")
    assert o.exit is HalmosExit.COUNTEREXAMPLE


def test_multi_path_setup_reports_no_outcome() -> None:
    """H-13 (M5): a setUp that branches yields no outcome at all (never a PASS); the scan maps that to UNKNOWN."""
    r = halmos_test(PROJECT, HalmosConfig(), match_contract="H7")
    assert r.outcomes == ()
    assert "Multiple paths were found in setUp()" in r.sandbox.stdout + r.sandbox.stderr
    with pytest.raises(KeyError):
        r.by_name("check_trivially_true")
