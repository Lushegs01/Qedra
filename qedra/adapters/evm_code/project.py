"""One call from a project directory to a Verify report: ingest, scan every fixture, optionally verify a supplied fix.

Used by ``qedra scan``, the REST API and the vault-exploit demo, so all three run exactly the same pipeline.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from qedra.adapters.evm_code.fix import Edit
from qedra.adapters.evm_code.ingest import ContractDef, ingest
from qedra.adapters.evm_code.scan import ScanConfig, scan_fixture
from qedra.adapters.evm_code.verify import verify_supplied_fix
from qedra.report.verify import VerifyReport, build, fix_entry
from qedra.sandbox.docker import remove_tree

DEFAULT_SOLC = "/opt/solc/solc-0.8.39"  # inside the analyser image


@dataclass(frozen=True)
class SuppliedFix:
    explanation: str
    edits: list[Edit]

    @classmethod
    def load(cls, path: Path) -> SuppliedFix:
        raw = json.loads(path.read_text())
        return cls(str(raw.get("explanation", "")), [Edit.model_validate(e) for e in raw["edits"]])


def _fixtures(model_fixtures: list[ContractDef], name: str | None) -> list[ContractDef]:
    if name is None:
        return model_fixtures
    out = [f for f in model_fixtures if f.name == name]
    if not out:
        raise ValueError(f"no fixture named {name!r}; found {[f.name for f in model_fixtures]}")
    return out


def scan_project(
    project: Path,
    cfg: ScanConfig,
    *,
    fixture: str | None = None,
    paths: tuple[str, ...] = (),
    fix: SuppliedFix | None = None,
    budget_s: float = 3600.0,
    progress: Callable[[str], None] = lambda _: None,
) -> list[VerifyReport]:
    """Scan each fixture (a test contract whose ``setUp`` deploys the system) and return one report per fixture."""
    project = project.resolve()
    progress(f"compiling {project.name} in the sandbox")
    model = ingest(project, solc=cfg.solc, image=cfg.image, paths=paths)
    fixtures = _fixtures(model.fixtures(), fixture)
    if not fixtures:
        raise ValueError("no fixture found: QEDRA scans the deployment written in a Foundry test's setUp()")
    reports = []
    for fx in fixtures:
        progress(f"checking {len(cfg.templates)} property templates against {fx.name}")
        scan = scan_fixture(project, model, fx, cfg, budget_s=budget_s)
        try:
            entry = None
            if fix is not None:
                progress("applying the supplied fix and re-checking the finding on the fixed code")
                rep = verify_supplied_fix(project, model, fx, replace(cfg), scan, fix.edits, fix.explanation)
                entry = fix_entry(rep, "supplied") if rep is not None else None
            reports.append(build(project, model, scan, fix=entry))
        finally:
            if scan.workspace is not None:
                remove_tree(scan.workspace.parent)
    return reports
