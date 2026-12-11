"""A real Verify scan as an API job (sandboxed), on the vault-exploit demo project. Fails without the image."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE
from qedra.api.app import create_app
from qedra.core.runtime.store import make_engine
from qedra.report.sarif_schema import errors as sarif_errors

pytestmark = pytest.mark.toolchain
ROOT = Path(__file__).parents[2]
TOKEN = "integration-token-0123456789"  # noqa: S105 - test-only bearer token
H = {"Authorization": f"Bearer {TOKEN}"}


def test_scan_job_finds_the_vault_bug_and_serves_every_format() -> None:
    if subprocess.run(["docker", "image", "inspect", ANALYSER_IMAGE], capture_output=True, check=False).returncode:
        pytest.fail(f"analyser image {ANALYSER_IMAGE} missing")
    c = TestClient(create_app(make_engine(), TOKEN, ROOT / "examples"))
    body = {"project": "vault-exploit/project", "fixture": "VaultFixture", "test_paths": ["test/VaultFixture.t.sol"],
            "invariant_runs": 8192, "halmos_timeout_s": 60}  # fmt: skip
    jid = c.post("/v1/scans", json=body, headers=H).json()["job"]
    end = time.monotonic() + 1500
    while (j := c.get(f"/v1/jobs/{jid}", headers=H).json())["status"] not in {"done", "failed"}:
        assert time.monotonic() < end, "scan job did not finish"
        time.sleep(2)
    assert j["status"] == "done", j.get("error")
    (rep,) = j["result"]["reports"]
    assert [p["id"] for p in rep["properties"] if p["outcome"] == "VIOLATED"] == ["erc4626_depositor_protection"]
    assert sarif_errors(c.get(f"/v1/jobs/{jid}/report?format=sarif", headers=H).json()) == []
    assert "<table>" in c.get(f"/v1/jobs/{jid}/report?format=html", headers=H).text
    poc = c.get(f"/v1/jobs/{jid}/poc", headers=H)
    assert "test_QEDRA_erc4626_depositor_protection" in poc.text
    assert "attachment" in poc.headers["content-disposition"]
