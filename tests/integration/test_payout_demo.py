"""M7 gate, end to end: the payout-agent demo across real processes (agent → TS MCP proxy → Guard gateway → bank MCP
server → mock bank). Fails, never skips, when Node or the built gateway is missing (as the Docker tests do)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_payout_agent_demo_runs_and_every_expectation_holds() -> None:
    assert shutil.which("node"), "Node 20+ is required for the payout-agent demo"
    assert (ROOT / "gateway" / "dist" / "proxy-cli.js").exists(), (
        "build the gateway: cd gateway && npm ci && npm run build"
    )
    out = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "payout-agent" / "demo.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert out.returncode == 0, out.stdout[-4000:] + out.stderr[-4000:]
    assert "Demo complete: every expectation held." in out.stdout
    assert " FAIL " not in out.stdout
