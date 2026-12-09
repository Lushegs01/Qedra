"""Parser for `forge test --json`, against real output captured from forge 1.10.1 in the sandbox."""

from __future__ import annotations

from pathlib import Path

import pytest

from qedra.adapters.evm_code.foundry import ForgeKind, ForgeOutputError, ForgeStatus, parse_forge_json

FIXTURE = Path(__file__).parents[1] / "fixtures" / "forge_test_s4.json"


def test_parses_real_forge_output() -> None:
    outcomes = {o.name.split("(")[0]: o for o in parse_forge_json(FIXTURE.read_text())}
    bug = outcomes["testFuzz_distribute_conserves"]
    assert bug.status is ForgeStatus.FAILURE
    assert bug.kind is ForgeKind.FUZZ
    assert bug.reason == "assertion failed: 7 != 6"
    assert bug.counterexample is not None
    assert bug.counterexample["Single"]["args"] == "6, 1"
    bounded = outcomes["testFuzz_distribute_conserves_upto5"]
    assert bounded.status is ForgeStatus.SUCCESS
    assert bounded.runs == 512


@pytest.mark.parametrize(
    "bad", ["", "Compiler run failed", "[]", '{"s": {"test_results": {"t": {"status": "Weird"}}}}']
)
def test_unparseable_output_raises_instead_of_guessing(bad: str) -> None:
    with pytest.raises(ForgeOutputError):
        parse_forge_json(bad)


INVARIANT_FAILURE = """{"test/S2.t.sol:S2Test": {"test_results": {"invariant_x()": {
  "status": "Failure", "reason": null, "counterexample": null,
  "kind": {"Invariant": {"runs": 1, "calls": 10, "reverts": 0}},
  "invariant_failures": [{"kind": "predicate", "name": "invariant_x", "reason": "assertion failed", "is_anchor": true,
    "counterexample": {"Sequence": [10, [{"func_name": "deposit", "raw_args": "0, 0"},
                                         {"func_name": "donate", "raw_args": "0, 48879"}]]}}]}}}}"""


def test_invariant_failure_shape_of_forge_1_10() -> None:
    """M1 finding F-6: top-level reason/counterexample are null for invariant failures."""
    (o,) = parse_forge_json(INVARIANT_FAILURE)
    assert o.status is ForgeStatus.FAILURE
    assert o.kind is ForgeKind.INVARIANT
    assert o.reason == "assertion failed"
    assert o.counterexample == {
        "Sequence": [{"func_name": "deposit", "raw_args": "0, 0"}, {"func_name": "donate", "raw_args": "0, 48879"}]
    }
