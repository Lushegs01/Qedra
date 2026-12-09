"""M1 Z3 spike: the pinned Z3 runs inside the analyser image under the sandbox (no network, read-only, UID 65534)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE
from qedra.sandbox.docker import SandboxSpec, run, stage_source

pytestmark = pytest.mark.toolchain
PROJECT = Path(__file__).parents[2] / "spikes" / "toolchain"

_PROBE = """
from fractions import Fraction
from qedra.core.analysis.smt import Query, check_z3_version, convert_minor_units_z3, rate_bounds
from qedra.core.models.money import convert_minor_units
check_z3_version()
q = Query(); cents, rate, k = q.int_var("cents"), q.real_var("rate"), q.int_var("kobo")
q.add(rate_bounds(rate, Fraction(1400), Fraction(1600)), k == convert_minor_units_z3(cents, 2, 2, rate))
q.add(k <= 100_000_000, cents > 70_000)
r = q.solve()
assert convert_minor_units(r.model["cents"], 2, 2, Fraction(r.model["rate"])) == r.model["kobo"]
q2 = Query(); x = q2.int_var("x"); q2.add(x * x * x == 2 * x * x * x + 1, x > 0)
print(r.status.value, q2.solve().status.value)
"""


@pytest.fixture(scope="module", autouse=True)
def _image() -> None:
    if os.environ.get("QEDRA_SKIP_TOOLCHAIN") == "1":
        pytest.skip("QEDRA_SKIP_TOOLCHAIN=1 set explicitly")
    if subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing")


def test_z3_runs_in_sandbox() -> None:
    res = run(
        SandboxSpec(
            image=ANALYSER_IMAGE,
            entrypoint="/opt/qedra/.venv/bin/python",
            command=("-I", "-c", _PROBE),
            source_dir=stage_source(PROJECT),
            timeout_s=120,
        )
    )
    assert res.exit_code == 0, res.stderr[-800:]
    assert res.stdout.split() == ["sat", "unsat"]
