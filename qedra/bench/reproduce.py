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

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE, FORGE_MIN_CPUS, FOUNDRY_SANDBOX_ENV
from qedra.bench.fetch import FETCHED, SOURCES, fetch
from qedra.bench.schema import ContractCase
from qedra.sandbox.docker import SandboxSpec, run, stage_source

SOLC_FOR = {"dvd": "/opt/solc/solc-0.8.25", "0.8.39": "/opt/solc/solc-0.8.39"}

# Written into every authored project at reproduce time, so cases hold only src/ and test/.
AUTHORED_FOUNDRY_TOML = """[profile.default]
src = "src"
test = "test"
libs = ["/opt/deps"]
remappings = ["forge-std/=/opt/deps/forge-std/src/"]
offline = true
auto_detect_solc = false
optimizer = false
evm_version = "cancun"
fs_permissions = []
"""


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


def _target(case: ContractCase) -> tuple[str, str, str]:
    """(test path, test name, solc path) for either kind of case."""
    if case.upstream is not None:
        up = case.upstream
        return up.test_path, up.test_name, SOLC_FOR[up.source]
    if case.authored is not None:
        au = case.authored
        return au.test_path, au.test_name, SOLC_FOR[au.solc]
    raise ReproduceError(f"{case.id}: neither upstream nor authored")


def _forge(project: Path, case: ContractCase, image: str) -> RunOutcome:
    test_path, test_name, solc = _target(case)
    res = run(
        SandboxSpec(
            image=image,
            entrypoint="forge",
            command=("test", "--match-path", test_path, "--match-test", f"^{test_name}\\(", "--json"),
            source_dir=stage_source(project),
            env={**FOUNDRY_SANDBOX_ENV, "FOUNDRY_SOLC": solc},
            memory_mb=6144,
            cpus=FORGE_MIN_CPUS,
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
        if name.startswith(f"{test_name}(")
    ]
    if len(results) != 1:
        raise ReproduceError(f"{case.id}: expected exactly one result for {test_name}, got {len(results)}")
    tr = results[0][1]
    return RunOutcome(passed=tr["status"] == "Success", reason=str(tr.get("reason") or ""))


def _base(case: ContractCase, case_dir: Path, tmp: Path) -> Path:
    """The vulnerable project: the fetched upstream plus our exploit diff, or the stored authored project."""
    vuln = tmp / "vulnerable"
    if case.upstream is not None:
        base = fetch(SOURCES[case.upstream.source], FETCHED)
        shutil.copytree(base, vuln, symlinks=False, ignore=shutil.ignore_patterns(".git", "out", "cache"))
        assert case.exploit_diff is not None  # noqa: S101 - enforced by the schema
        _apply(vuln, case_dir / case.exploit_diff)
    else:
        shutil.copytree(case_dir / "project", vuln, symlinks=False, ignore=shutil.ignore_patterns("out", "cache"))
        (vuln / "foundry.toml").write_text(AUTHORED_FOUNDRY_TOML)
    return vuln


def reproduce(case: ContractCase, case_dir: Path, *, image: str = ANALYSER_IMAGE) -> Reproduction:
    with tempfile.TemporaryDirectory(prefix=f"qedra-bench-{case.id}-") as tmp:
        vuln = _base(case, case_dir, Path(tmp))
        patched = Path(tmp) / "patched"
        shutil.copytree(vuln, patched)
        _apply(patched, case_dir / case.patch_diff)
        return Reproduction(case.id, _forge(vuln, case, image), _forge(patched, case, image))
