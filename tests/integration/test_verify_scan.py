"""M5 Verify pipeline end to end in the sandbox, on a dev-split case (never a held-out one)."""

from __future__ import annotations

import os
import subprocess

import pytest

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE
from qedra.bench.verify_check import check_case

pytestmark = pytest.mark.toolchain
CASE = "qa-unprotected-mint"  # dev split


@pytest.fixture(scope="module", autouse=True)
def _image() -> None:
    if os.environ.get("QEDRA_SKIP_TOOLCHAIN") == "1":
        pytest.skip("QEDRA_SKIP_TOOLCHAIN=1 set explicitly")
    if subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing")


def test_template_finds_the_bug_with_a_poc_the_patch_repairs() -> None:
    r = check_case(CASE, {"invariant_runs": 64, "seq_lengths": (1,), "halmos_timeout_s": 300})
    assert r.error is None
    assert r.post_exploit_error is None
    assert r.found
    assert r.found_by == ["no_free_lunch"]
    assert r.case_outcome == "VIOLATED"
    row = next(x for x in r.rows if x.template == "no_free_lunch")
    assert row.outcome == "VIOLATED"
    assert row.poc_passes_on_patched
    assert row.broken_by_exploit
    assert row.poc_steps is not None
    assert row.poc_steps >= 2
    # templates that do not apply are UNKNOWN(out_of_scope), never passing
    for x in r.rows:
        if x.applies is False:
            assert (x.outcome, x.unknown_reason) == ("UNKNOWN", "out_of_scope")


def test_a_bounded_proof_below_the_bug_depth_is_a_scope_gap_not_a_pass() -> None:
    """Fuzzing too weak to find the 2-transaction bug; Halmos proves 1 transaction; the harness must call it a gap."""
    r = check_case(CASE, {"invariant_runs": 1, "invariant_depth": 1, "seq_lengths": (1,), "halmos_timeout_s": 300})
    assert r.error is None
    assert r.post_exploit_error is None
    assert not r.found
    row = next(x for x in r.rows if x.template == "no_free_lunch")
    assert row.outcome == "PROVEN"
    assert row.scope is not None
    assert row.scope["max_sequence_length"] == 1
    assert row.broken_by_exploit is True
    assert row.classification == "scope_gap"
