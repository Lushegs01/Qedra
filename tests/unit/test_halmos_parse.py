"""Halmos JSON parsing and scope derivation, against real halmos 0.3.3 output captured in the M1 spike."""

from __future__ import annotations

from pathlib import Path

import pytest

from qedra.adapters.evm_code.halmos import (
    HalmosConfig,
    HalmosExit,
    HalmosOutputError,
    halmos_scope,
    parse_halmos_json,
)
from qedra.core.models.scope import BugRequirement

FIX = Path(__file__).parents[1] / "fixtures"


def _by(name: str, fixture: str) -> object:
    outs = parse_halmos_json((FIX / fixture).read_text())
    return next(o for o in outs if o.name.startswith(name + "("))


def test_default_run_outcomes() -> None:
    outs = {o.name.split("(")[0]: o for o in parse_halmos_json((FIX / "halmos_default_bounds.json").read_text())}
    assert outs["check_transfer_conserves"].exit is HalmosExit.PASS
    infl = outs["check_second_deposit_mints_shares"]
    assert infl.exit is HalmosExit.COUNTEREXAMPLE
    assert infl.valid_models
    # keyed by halmos full_name (H-14), not by its truncated variable_name
    assert infl.valid_models[0].values["p_d2_uint256_4e639e1_00"] == 1  # 1 wei deposit rounds to 0 shares
    assert outs["check_owner_survives_upgrade"].loop_bound_hit  # FAIL found despite the bound
    assert outs["check_delegate_to_symbolic_impl"].exit is HalmosExit.EXCEPTION  # H-6
    assert outs["check_distribute_conserves"].exit is HalmosExit.STUCK  # H-5 symbolic-size array
    assert outs["check_paused_blocks_all_withdrawals"].exit is HalmosExit.COUNTEREXAMPLE


def test_partial_loop_bound_pass_is_flagged() -> None:
    """H-1: halmos says PASS (exit 0) although length-6 paths were cut at --loop 4."""
    (o,) = parse_halmos_json((FIX / "halmos_h4_loop4_len2_6.json").read_text())
    assert o.exit is HalmosExit.PASS
    assert o.loop_bound_hit
    cfg = HalmosConfig(loop=4, array_lengths={"r": (2, 6)})
    scope = halmos_scope(cfg, o)
    assert scope.max_loop_iterations == 4
    s4_bug = BugRequirement(loop_iterations=6, min_dynamic_array_length=6)
    assert not scope.covers(s4_bug)  # correctly a scope gap, never a false PROVEN claim of coverage


def test_default_bounds_scope_excludes_s4_bug() -> None:
    """H-2: --loop 8 with default array lengths still PASSes S4; the scope must not cover the depth-6 bug."""
    o = _by("check_distribute_conserves_symarray", "halmos_default_bounds.json")
    scope = halmos_scope(HalmosConfig(loop=8), o)  # type: ignore[arg-type]
    assert scope.max_loop_iterations == 8
    assert not scope.covers(BugRequirement(loop_iterations=6, min_dynamic_array_length=6))


def test_scope_only_for_pass() -> None:
    o = _by("check_second_deposit_mints_shares", "halmos_default_bounds.json")
    with pytest.raises(ValueError, match="only a PASS"):
        halmos_scope(HalmosConfig(), o)  # type: ignore[arg-type]


def test_config_argv_pins_every_scope_flag() -> None:
    argv = HalmosConfig(loop=8, array_lengths={"r": (2, 6), "xs": (3,)}).argv()
    flags = dict(zip(argv[::2], argv[1::2], strict=False))
    assert flags["--config"] == "/opt/qedra-halmos/halmos.toml"  # H-4: project halmos.toml ignored
    assert flags["--loop"] == "8"
    assert flags["--width"] == "0"
    assert flags["--depth"] == "0"
    assert flags["--array-lengths"] == "r={2,6},xs=3"
    assert flags["--solver"] == "yices"
    with pytest.raises(ValueError, match=">= 1"):
        HalmosConfig(loop=0)


@pytest.mark.parametrize("bad", ["", "not json", "{}", '{"test_results": {"C": [{"name": "t", "exitcode": 9}]}}'])
def test_bad_output_raises(bad: str) -> None:
    with pytest.raises(HalmosOutputError):
        parse_halmos_json(bad)
