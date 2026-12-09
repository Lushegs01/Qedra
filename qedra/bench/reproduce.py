"""Reproduce a contract case in the sandbox: the exploit must succeed on the vulnerable version and fail on the
patched one (M2 gate). Diffs are applied to a private copy of the fetched project; nothing runs on the host.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE, FOUNDRY_SANDBOX_ENV
from qedra.bench.fetch import FETCHED, SOURCES, fetch
from qedra.bench.schema import ContractCase
from qedra.sandbox.docker import SandboxSpec, run, stage_source

SOLC_FOR = {"dvd": "/opt/solc/solc-0.8.25"}


class ReproduceError(RuntimeError):
    pass


@dataclass(frozen=True)
class RunOutcome:
    passed: bool
    reason: str


@dataclass(frozen=True)
class Reproduction:
    case_id: str
    vulnerable: RunOutcome
    patched: RunOutcome

    @property
    def reproduces(self) -> bool:
        return self.vulnerable.passed and not self.patched.passed


def _apply(workdir: Path, diff: Path) -> None:
    r = subprocess.run(  # noqa: S603
        ["git", "apply", "--whitespace=nowarn", str(diff.resolve())],  # noqa: S607
        cwd=workdir,
        capture_output=True,
        text=True,
        check=False,
    )
    if r.returncode:
        raise ReproduceError(f"{diff.name} does not apply: {r.stderr.strip()[-400:]}")


def _forge(project: Path, case: ContractCase, image: str) -> RunOutcome:
    up = case.upstream
    if up is None:
        raise ReproduceError(f"{case.id}: no upstream")
    res = run(
        SandboxSpec(
            image=image,
            entrypoint="forge",
            command=("test", "--match-path", up.test_path, "--match-test", f"^{up.test_name}\\(", "--json"),
            source_dir=stage_source(project),
            env={**FOUNDRY_SANDBOX_ENV, "FOUNDRY_SOLC": SOLC_FOR[up.source]},
            memory_mb=6144,
            tmpfs_mb=3072,
            timeout_s=900,
        )
    )
    if res.timed_out:
        raise ReproduceError(f"{case.id}: forge timed out")
    try:
        doc = json.loads(res.stdout)
    except json.JSONDecodeError as e:
        raise ReproduceError(f"{case.id}: forge produced no JSON (exit {res.exit_code}): {res.stderr[-600:]}") from e
    results = [
        (name, tr)
        for suite in doc.values()
        for name, tr in suite["test_results"].items()
        if name.startswith(f"{up.test_name}(")
    ]
    if len(results) != 1:
        raise ReproduceError(f"{case.id}: expected exactly one result for {up.test_name}, got {len(results)}")
    tr = results[0][1]
    return RunOutcome(passed=tr["status"] == "Success", reason=str(tr.get("reason") or ""))


def reproduce(case: ContractCase, case_dir: Path, *, image: str = ANALYSER_IMAGE) -> Reproduction:
    if case.upstream is None:
        raise ReproduceError("authored cases are reproduced by reproduce_authored (not yet implemented)")
    base = fetch(SOURCES[case.upstream.source], FETCHED)
    with tempfile.TemporaryDirectory(prefix=f"qedra-bench-{case.id}-") as tmp:
        vuln = Path(tmp) / "vulnerable"
        shutil.copytree(base, vuln, symlinks=False, ignore=shutil.ignore_patterns(".git", "out", "cache"))
        _apply(vuln, case_dir / case.exploit_diff)
        patched = Path(tmp) / "patched"
        shutil.copytree(vuln, patched)
        _apply(patched, case_dir / case.patch_diff)
        return Reproduction(case.id, _forge(vuln, case, image), _forge(patched, case, image))
