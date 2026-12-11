"""Vault-exploit demo (spec 12.1) end to end in the sandbox: find, reproduce, fix, re-check, report.

Fails, never skips, without Docker and the analyser image.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE
from qedra.report.sarif_schema import errors as sarif_errors
from qedra.report.verify import VerifyReport

pytestmark = pytest.mark.toolchain

DEMO = Path(__file__).parents[2] / "examples" / "vault-exploit" / "demo.py"


@pytest.fixture(scope="module")
def demo_run(tmp_path_factory: pytest.TempPathFactory) -> tuple[VerifyReport, Path]:
    if subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing")
    spec = importlib.util.spec_from_file_location("vault_demo", DEMO)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["vault_demo"] = mod
    spec.loader.exec_module(mod)
    out = tmp_path_factory.mktemp("vault-demo")
    return mod.run(out, halmos_timeout_s=60.0, quiet=True), out


def test_vault_demo_finds_the_share_inflation_bug_with_a_poc(demo_run: tuple[VerifyReport, Path]) -> None:
    r, out = demo_run
    (hit,) = [p for p in r.properties if p.outcome == "VIOLATED"]
    assert hit.id == "erc4626_depositor_protection"
    assert hit.checker == "foundry-invariant"
    assert any("Vault.deposit" in s.call for s in hit.poc_steps)
    assert r.poc_source is not None
    assert "test_QEDRA_erc4626_depositor_protection" in r.poc_source
    assert (out / "QedraPoc.t.sol").is_file()


def test_vault_demo_fix_is_not_proven(demo_run: tuple[VerifyReport, Path]) -> None:
    """H-15: the fix makes the PoC pass and fuzzing finds nothing, but nothing proves it, and the report says so."""
    r, _ = demo_run
    f = r.fix
    assert f is not None
    assert f.source == "supplied"
    assert f.applied
    assert f.compiles
    assert f.poc_passes
    assert f.recheck_outcome == "UNKNOWN"
    assert f.verified is False


def test_vault_demo_writes_all_report_formats(demo_run: tuple[VerifyReport, Path]) -> None:
    _, out = demo_run
    assert VerifyReport.model_validate_json((out / "report.json").read_text()).fixture == "VaultFixture"
    assert "VIOLATED" in (out / "report.md").read_text()
    assert "<table>" in (out / "report.html").read_text()
    assert sarif_errors(json.loads((out / "report.sarif").read_text())) == []
