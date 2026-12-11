"""Fix suggestion and fix verification (spec 6.6). The LLM proposes an edit; QEDRA re-checks the edited code.

A fix is *verified* only if, on a copy of the project with the edits applied: it compiles, the finding's own PoC now
passes, and the violated property is then re-checked by the normal checkers. The report carries the re-check's verdict
(PROVEN with its Scope, or UNKNOWN, or VIOLATED again), so "verified" never means more than what was checked.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from qedra.core.llm.client import LLMClient, LLMError


class Edit(BaseModel):
    path: str
    search: str
    replace: str


class FixProposal(BaseModel):
    explanation: str = Field(description="root cause and fix, two sentences")
    edits: list[Edit]


class FixError(ValueError):
    pass


@dataclass
class FixReport:
    finding: str  # property id
    explanation: str = ""
    applied: bool = False
    compiles: bool = False
    poc_passes: bool = False
    recheck_outcome: str | None = None  # PROVEN | UNKNOWN | VIOLATED of the re-checked property
    recheck_detail: str = ""
    error: str | None = None
    diff: str = ""

    @property
    def verified(self) -> bool:
        return self.applied and self.compiles and self.poc_passes and self.recheck_outcome == "PROVEN"


def apply_edits(project: Path, edits: list[Edit], allowed: set[str]) -> str:
    """Apply exact replacements in place; every search must occur exactly once. Returns a readable diff."""
    import difflib  # noqa: PLC0415

    before: dict[str, str] = {}
    for e in edits:
        if e.path not in allowed:
            raise FixError(f"{e.path} is not one of the system's source files")
        f = project / e.path
        text = f.read_text()
        before.setdefault(e.path, text)
        n = text.count(e.search)
        if n != 1:
            raise FixError(f"search text occurs {n} times in {e.path} (must be exactly once)")
        f.write_text(text.replace(e.search, e.replace))
    out = []
    for p, old in before.items():
        new = (project / p).read_text().splitlines(True)
        out.append("".join(difflib.unified_diff(old.splitlines(True), new, f"a/{p}", f"b/{p}")))
    return "".join(out)


def propose_and_verify(
    client: LLMClient,
    project: Path,
    inputs: dict[str, str],
    *,
    finding: str,
    statement: str,
    poc_source: str,
    allowed: set[str],
    recheck: Callable[[Path], tuple[bool, bool, str, str]],
) -> FixReport:
    """``recheck(fixed) -> (compiles, poc_passes, outcome, detail)`` runs the PoC and the property's checkers."""
    rep = FixReport(finding)
    try:
        prop = client.call(
            "propose_fix",
            {**inputs, "property": f"{finding}: {statement}", "poc": poc_source},
            FixProposal,
            "strong",
        )
    except LLMError as e:
        rep.error = f"{e.kind}: {e.detail}"
        return rep
    return verify_fix(project, prop.edits, prop.explanation, finding=finding, allowed=allowed, recheck=recheck)


def verify_fix(
    project: Path,
    edits: list[Edit],
    explanation: str,
    *,
    finding: str,
    allowed: set[str],
    recheck: Callable[[Path], tuple[bool, bool, str, str]],
) -> FixReport:
    """Apply ``edits`` to a copy of ``project`` and re-check it. Used for LLM proposals and for fixes a person supplies;
    either way the fix counts as verified only on the re-check's own evidence."""
    rep = FixReport(finding, explanation=explanation)
    dest = Path(tempfile.mkdtemp(prefix="qedra-fix-")) / "p"
    shutil.copytree(project, dest, symlinks=True, ignore=shutil.ignore_patterns("out", "cache"))
    try:
        rep.diff = apply_edits(dest, edits, allowed)
        rep.applied = True
        rep.compiles, rep.poc_passes, outcome, rep.recheck_detail = recheck(dest)
        rep.recheck_outcome = outcome
    except FixError as e:
        rep.error = str(e)
    except Exception as e:  # a failed re-check is reported, never treated as a verified fix
        rep.error = f"{type(e).__name__}: {e}"[:1000]
    finally:
        shutil.rmtree(dest.parent, ignore_errors=True)
    return rep
