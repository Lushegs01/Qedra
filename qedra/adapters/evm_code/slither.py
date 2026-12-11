"""Run Slither in the sandbox and parse its output into typed, *hypothesis-only* facts.

Facts established in the M1 spike (spikes/toolchain-slither.md, docs/TOOLCHAIN_LIMITS.md S-1..S-10):

* **S-1/S-2/S-3** Slither's state read/write sets and low-level-call list do not see inline assembly: storage written
  with Yul ``sstore`` (S4 sample) and a Yul ``delegatecall`` (S3 proxy) are invisible, and ``sstore(CONST, v)`` is
  reported as a write *to the constant*. Our extractor (``tools/slither_extract.py``) reports the Yul builtins each
  function reaches and sets ``facts_complete = False`` whenever any assembly is reachable. Consumers must treat the
  sets of such a function as a lower bound.
* **S-4/S-6** Detector results are neither sound nor complete. None of the semantic bugs in S2/S4/S5 is reported, and
  some reported results are false in context. So nothing here ever becomes a verdict: a detector result is a lead
  for property proposal (M5/M6), and "no findings" never means safe.
* **S-5** A storage-layout collision between implementations is only reported by ``slither-check-upgradeability``
  when QEDRA names the V1/V2 pair explicitly.
* **S-8** solc-select is pre-populated from the sha256-verified compilers and ``SOLC_VERSION`` is always set, so it
  can never auto-download; an uninstalled version is an error (-> UNKNOWN), never a fetch.
* **S-9** ``slither`` exits 255 whenever it has results; only the JSON ``success`` flag says whether the run worked.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE, FOUNDRY_SANDBOX_ENV
from qedra.sandbox.docker import SandboxResult, SandboxSpec, run, stage_source

SLITHER_VERSION = "0.11.6"
SOLC_SELECT_VERSION = "1.2.0"
SLITHER_VENV = "/opt/slither"
SLITHER_BIN = f"{SLITHER_VENV}/bin/slither"
UPGRADEABILITY_BIN = f"{SLITHER_VENV}/bin/slither-check-upgradeability"
SLITHER_PYTHON = f"{SLITHER_VENV}/bin/python"
EXTRACTOR = "/opt/qedra/qedra/adapters/evm_code/tools/slither_extract.py"
FACTS_SCHEMA = "qedra.slither_facts/1"
INSTALLED_SOLC = ("0.8.20", "0.8.25", "0.8.39")
DEFAULT_SOLC = "0.8.39"

_SOLC_RE = re.compile(r"^\d+\.\d+\.\d+$")


class SlitherOutputError(RuntimeError):
    """Slither did not run to completion or produced output we cannot parse. Callers map this to UNKNOWN."""


def slither_env(solc_version: str = DEFAULT_SOLC) -> dict[str, str]:
    """Environment for every Slither process: solc-select reads its artifacts under VIRTUAL_ENV (S-8)."""
    if not _SOLC_RE.match(solc_version):
        raise ValueError(f"not a solc version: {solc_version!r}")
    return {**FOUNDRY_SANDBOX_ENV, "VIRTUAL_ENV": SLITHER_VENV, "SOLC_VERSION": solc_version}


# --- detector results ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceLocation:
    file: str
    lines: tuple[int, ...]


@dataclass(frozen=True)
class DetectorResult:
    """One Slither detector result. A lead, never a verdict (S-4/S-6)."""

    check: str
    impact: str | None  # absent in slither-check-upgradeability output (S-9)
    confidence: str | None
    description: str
    id: str
    first_location: SourceLocation | None
    element_names: tuple[str, ...]


def _str(d: dict[str, Any], key: str) -> str:
    v = d.get(key)
    if not isinstance(v, str):
        raise SlitherOutputError(f"detector result field {key!r} missing or not a string")
    return v


def _opt_str(d: dict[str, Any], key: str) -> str | None:
    v = d.get(key)
    if v is not None and not isinstance(v, str):
        raise SlitherOutputError(f"detector result field {key!r} is not a string")
    return v


def _location(elements: list[Any]) -> SourceLocation | None:
    for e in elements:
        sm = e.get("source_mapping") if isinstance(e, dict) else None
        if isinstance(sm, dict) and isinstance(sm.get("filename_relative"), str):
            lines = sm.get("lines") or []
            if not all(isinstance(x, int) for x in lines):
                raise SlitherOutputError("source_mapping.lines is not a list of ints")
            return SourceLocation(file=sm["filename_relative"], lines=tuple(lines))
    return None


def _detector(d: Any) -> DetectorResult:
    if not isinstance(d, dict):
        raise SlitherOutputError("detector result is not an object")
    elements = d.get("elements", [])
    if not isinstance(elements, list):
        raise SlitherOutputError("detector 'elements' is not a list")
    return DetectorResult(
        check=_str(d, "check"),
        impact=_opt_str(d, "impact"),
        confidence=_opt_str(d, "confidence"),
        description=_str(d, "description"),
        id=_str(d, "id"),
        first_location=_location(elements),
        element_names=tuple(str(e.get("name")) for e in elements if isinstance(e, dict) and "name" in e),
    )


def _envelope(raw: str) -> dict[str, Any]:
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as e:
        raise SlitherOutputError(f"slither JSON is not valid JSON: {e}") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("success"), bool):
        raise SlitherOutputError("slither JSON has no boolean 'success'")
    if not doc["success"]:  # S-9: the exit code cannot tell us this
        raise SlitherOutputError(f"slither reported failure: {str(doc.get('error'))[:500]}")
    results = doc.get("results")
    if results is None:
        results = {}
    if not isinstance(results, dict):
        raise SlitherOutputError("slither 'results' is not an object")
    return results


def parse_slither_json(raw: str) -> tuple[DetectorResult, ...]:
    """Parse ``slither --json`` output. Raises :class:`SlitherOutputError` unless the run succeeded."""
    detectors = _envelope(raw).get("detectors", [])
    if not isinstance(detectors, list):
        raise SlitherOutputError("slither 'detectors' is not a list")
    return tuple(_detector(d) for d in detectors)


@dataclass(frozen=True)
class UpgradeabilityReport:
    proxy_present: bool
    v2_present: bool
    results: tuple[DetectorResult, ...]

    def checks(self) -> frozenset[str]:
        return frozenset(r.check for r in self.results)


def parse_upgradeability_json(raw: str) -> UpgradeabilityReport:
    """Parse ``slither-check-upgradeability --json`` output (same envelope, different ``results`` keys)."""
    results = _envelope(raw)
    proxy, v2 = results.get("proxy-present"), results.get("contract_v2-present")
    if not isinstance(proxy, bool) or not isinstance(v2, bool):
        raise SlitherOutputError("upgradeability JSON lacks proxy-present / contract_v2-present booleans")
    detectors = results.get("detectors") or []
    if not isinstance(detectors, list):
        raise SlitherOutputError("upgradeability 'detectors' is not a list")
    return UpgradeabilityReport(proxy_present=proxy, v2_present=v2, results=tuple(_detector(d) for d in detectors))


# --- structural facts ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FunctionFacts:
    full_name: str
    canonical_name: str
    declared_in: str
    visibility: str
    view: bool
    pure: bool
    payable: bool
    modifiers: tuple[str, ...]
    state_read: frozenset[str]
    state_written: frozenset[str]
    condition_state_read: frozenset[str]
    internal_calls: frozenset[str]
    high_level_calls: frozenset[str]
    low_level_calls: frozenset[str]
    yul_builtins: frozenset[str]
    reaches_assembly: bool
    facts_complete: bool  # False => every set above is a lower bound only (S-1..S-3)


@dataclass(frozen=True)
class StateVariable:
    name: str
    type: str
    constant: bool
    immutable: bool


@dataclass(frozen=True)
class ContractFacts:
    name: str
    file: str
    kind: str
    is_abstract: bool
    linearization: tuple[str, ...]
    state_variables: tuple[StateVariable, ...]
    functions: tuple[FunctionFacts, ...]

    def function(self, full_name: str) -> FunctionFacts:
        for f in self.functions:
            if f.full_name == full_name:
                return f
        raise KeyError(f"{self.name} has no function {full_name}")


def _req(d: dict[str, Any], key: str, typ: type) -> Any:
    v = d.get(key)
    if not isinstance(v, typ):
        raise SlitherOutputError(f"facts field {key!r} missing or not {typ.__name__}")
    return v


def _strs(d: dict[str, Any], key: str) -> list[str]:
    v = _req(d, key, list)
    if not all(isinstance(x, str) for x in v):
        raise SlitherOutputError(f"facts field {key!r} is not a list of strings")
    return [str(x) for x in v]


def _function_facts(d: Any) -> FunctionFacts:
    if not isinstance(d, dict):
        raise SlitherOutputError("function facts entry is not an object")
    yul = frozenset(_strs(d, "yul_builtins"))
    asm = _req(d, "reaches_assembly", bool)
    complete = _req(d, "facts_complete", bool)
    if complete and (yul or asm):  # never trust a completeness claim the evidence contradicts
        raise SlitherOutputError(f"{d.get('canonical_name')}: facts_complete with reachable assembly")
    return FunctionFacts(
        full_name=_req(d, "full_name", str),
        canonical_name=_req(d, "canonical_name", str),
        declared_in=_req(d, "declared_in", str),
        visibility=_req(d, "visibility", str),
        view=_req(d, "view", bool),
        pure=_req(d, "pure", bool),
        payable=_req(d, "payable", bool),
        modifiers=tuple(_strs(d, "modifiers")),
        state_read=frozenset(_strs(d, "state_read")),
        state_written=frozenset(_strs(d, "state_written")),
        condition_state_read=frozenset(_strs(d, "condition_state_read")),
        internal_calls=frozenset(_strs(d, "internal_calls")),
        high_level_calls=frozenset(_strs(d, "high_level_calls")),
        low_level_calls=frozenset(_strs(d, "low_level_calls")),
        yul_builtins=yul,
        reaches_assembly=asm,
        facts_complete=complete,
    )


def _contract_facts(d: Any) -> ContractFacts:
    if not isinstance(d, dict):
        raise SlitherOutputError("contract facts entry is not an object")
    svars = []
    for v in _req(d, "state_variables", list):
        if not isinstance(v, dict):
            raise SlitherOutputError("state variable entry is not an object")
        svars.append(
            StateVariable(
                name=_req(v, "name", str),
                type=_req(v, "type", str),
                constant=_req(v, "constant", bool),
                immutable=_req(v, "immutable", bool),
            )
        )
    return ContractFacts(
        name=_req(d, "name", str),
        file=_req(d, "file", str),
        kind=_req(d, "kind", str),
        is_abstract=_req(d, "is_abstract", bool),
        linearization=tuple(_strs(d, "linearization")),
        state_variables=tuple(svars),
        functions=tuple(_function_facts(f) for f in _req(d, "functions", list)),
    )


def parse_facts_json(raw: str) -> dict[str, ContractFacts]:
    """Parse the extractor's output into contract facts keyed by contract name."""
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as e:
        raise SlitherOutputError(f"facts output is not valid JSON: {e}") from e
    if not isinstance(doc, dict) or doc.get("schema") != FACTS_SCHEMA:
        raise SlitherOutputError(f"facts output does not declare schema {FACTS_SCHEMA}")
    out: dict[str, ContractFacts] = {}
    for c in _req(doc, "contracts", list):
        cf = _contract_facts(c)
        if cf.name in out:  # Slither allows duplicate names across files; we refuse to guess which one is meant
            raise SlitherOutputError(f"duplicate contract name {cf.name}")
        out[cf.name] = cf
    return out


# --- sandboxed runners ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SlitherRun:
    sandbox: SandboxResult


def _spec(
    project: Path, entrypoint: str, cmd: tuple[str, ...], outdir: Path, *, solc: str, image: str, timeout_s: float
) -> SandboxSpec:
    return SandboxSpec(
        image=image,
        entrypoint=entrypoint,
        command=cmd,
        source_dir=stage_source(project),
        output_dir=outdir,
        env=slither_env(solc),
        memory_mb=4096,
        tmpfs_mb=1024,
        timeout_s=timeout_s,
    )


def _outdir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="qedra-slither-"))
    os.chmod(d, 0o777)  # noqa: S103 - the sandbox user (65534) writes the JSON report here; dir is private tmp
    return d


def _report(res: SandboxResult, path: Path, what: str, timeout_s: float) -> str:
    try:
        return _read_report(res, path, what, timeout_s)
    finally:
        shutil.rmtree(path.parent, ignore_errors=True)


def _read_report(res: SandboxResult, path: Path, what: str, timeout_s: float) -> str:
    if res.timed_out:
        raise SlitherOutputError(f"{what} timed out after {timeout_s}s")
    if not path.exists():
        raise SlitherOutputError(f"{what} wrote no report (exit {res.exit_code}): {res.stderr[-500:]}")
    return path.read_text()


def slither_detect(
    project: Path, *, solc: str = DEFAULT_SOLC, image: str = ANALYSER_IMAGE, timeout_s: float = 600.0
) -> tuple[DetectorResult, ...]:
    """Run all Slither detectors on a Foundry project in the sandbox."""
    outdir = _outdir()
    cmd = (".", "--json", "/out/slither.json", "--disable-color")
    res = run(_spec(project, SLITHER_BIN, cmd, outdir, solc=solc, image=image, timeout_s=timeout_s))
    return parse_slither_json(_report(res, outdir / "slither.json", "slither", timeout_s))


def slither_facts(
    project: Path, *, solc: str = DEFAULT_SOLC, image: str = ANALYSER_IMAGE, timeout_s: float = 600.0
) -> dict[str, ContractFacts]:
    """Extract structural facts for every contract under ``src/`` in the sandbox."""
    res = run(
        _spec(project, SLITHER_PYTHON, ("-I", EXTRACTOR, "."), _outdir(), solc=solc, image=image, timeout_s=timeout_s)
    )
    if res.timed_out:
        raise SlitherOutputError(f"fact extraction timed out after {timeout_s}s")
    if res.exit_code != 0:
        raise SlitherOutputError(f"fact extraction failed (exit {res.exit_code}): {res.stderr[-500:]}")
    return parse_facts_json(res.stdout)


def check_upgradeability(
    project: Path,
    contract: str,
    *,
    new_contract: str | None = None,
    proxy: str | None = None,
    solc: str = DEFAULT_SOLC,
    image: str = ANALYSER_IMAGE,
    timeout_s: float = 600.0,
) -> UpgradeabilityReport:
    """Run slither-check-upgradeability. The V1/V2 (or proxy) pairing must be given explicitly (S-5)."""
    if new_contract is None and proxy is None:
        raise ValueError("name a new implementation and/or a proxy: the check cannot infer the pairing (S-5)")
    outdir = _outdir()
    cmd = [".", contract, "--json", "/out/upgradeability.json"]
    if new_contract:
        cmd += ["--new-contract-name", new_contract]
    if proxy:
        cmd += ["--proxy-name", proxy]
    res = run(_spec(project, UPGRADEABILITY_BIN, tuple(cmd), outdir, solc=solc, image=image, timeout_s=timeout_s))
    return parse_upgradeability_json(_report(res, outdir / "upgradeability.json", "upgradeability", timeout_s))
