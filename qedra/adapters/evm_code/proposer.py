"""LLM-proposed properties for Verify (spec 6.2-6.3). The LLM proposes; the checkers decide.

A proposed property becomes a :class:`Template` with its own harness members (D-096): snapshots taken right after
setUp and parameterless helper functions, all compiled as ``view``. It then goes through exactly the checks a
library template does (fuzzing, Halmos, PoC replay, the benchmark's false-PROVEN check). Before that it must pass
validation (spec 6.3): it compiles, and it holds on the system as deployed. A candidate that fails either gets one
repair round, first on the cheap model and then once on the strong one (Rule 13); if it still fails it is dropped,
and the drop is reported.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from qedra.adapters.evm_code.foundry import ForgeOutputError, forge_test
from qedra.adapters.evm_code.harness import GEN_DIR, Workspace, _accounts_fn, _head, _members, _setup, makeaddr_override
from qedra.adapters.evm_code.solguard import GuardError, property_body, property_expression
from qedra.adapters.evm_code.templates import Template
from qedra.core.llm.client import REPAIR_LADDER, LLMClient, LLMError

Elementary = Literal["uint256", "int256", "address", "bool", "bytes32"]
MAX_PROPERTIES = 8
VALIDATE_FILE = f"{GEN_DIR}/QedraValidate.t.sol"


class Snapshot(BaseModel):
    name: str = Field(description="s_<lowercase_name>")
    type: Elementary
    expr: str = Field(description="view expression evaluated right after setUp")


class Helper(BaseModel):
    name: str = Field(description="h_<lowercase_name>; takes no parameters")
    returns: Elementary
    body: str = Field(description="Solidity statements of a view function body, ending in a return")


class ProposedProperty(BaseModel):
    id: str = Field(description="snake_case, at most 40 characters")
    statement: str = Field(description="the property in one plain sentence")
    economic: bool
    rationale: str = Field(description="why this property should hold and how it could fail; two sentences at most")
    applies: str = Field(description="view bool expression; 'true' when it always applies")
    snapshots: list[Snapshot]
    helpers: list[Helper]
    predicate: str = Field(description="view bool expression that must hold after any attacker transactions")


class Proposal(BaseModel):
    properties: list[ProposedProperty]


_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_SNAP = re.compile(r"^s_[a-z][a-z0-9_]{0,30}$")
_HELP = re.compile(r"^h_[a-z][a-z0-9_]{0,30}$")


@dataclass(frozen=True)
class Candidate:
    index: int
    proposed: ProposedProperty
    template: Template


@dataclass
class ProposalReport:
    accepted: list[Template] = field(default_factory=list)
    dropped: list[tuple[str, str]] = field(default_factory=list)  # (property id, why)
    repaired: list[str] = field(default_factory=list)
    llm_error: str | None = None  # the proposal call itself failed (kind: detail)


def to_template(pp: ProposedProperty, k: int) -> Template:
    """Check and rename one proposal into a harness template. Raises GuardError with a message for the model."""
    if not _ID.match(pp.id):
        raise GuardError(f"id {pp.id!r} must be snake_case, at most 40 characters")
    tid = f"llm{k}_{pp.id}"[:48]
    prefix = f"qp{k}_"
    names: dict[str, str] = {}
    for s in pp.snapshots:
        if not _SNAP.match(s.name):
            raise GuardError(f"snapshot name {s.name!r} must match s_<lowercase>")
        names[s.name] = prefix + s.name
    for h in pp.helpers:
        if not _HELP.match(h.name):
            raise GuardError(f"helper name {h.name!r} must match h_<lowercase>")
        names[h.name] = "_" + prefix + h.name
    if len(names) != len(pp.snapshots) + len(pp.helpers):
        raise GuardError("snapshot and helper names must be distinct")

    def rename(code: str) -> str:
        return re.sub(r"\b[sh]_[a-z][a-z0-9_]*\b", lambda m: names.get(m.group(0), m.group(0)), code)

    lines = [f"    // proposed property {tid} (LLM hypothesis, checked like any template)"]
    init = []
    for s in pp.snapshots:
        e = rename(property_expression(s.expr))
        lines.append(f"    {s.type} internal {names[s.name]};")
        lines.append(
            f"    function _{names[s.name]}_take() internal view returns ({s.type}) {{\n        return ({e});\n    }}"
        )
        init.append(f"{names[s.name]} = _{names[s.name]}_take();")
    for h in pp.helpers:
        b = rename(property_body(h.body))
        lines.append(f"    function {names[h.name]}() internal view returns ({h.returns}) {{\n        {b}\n    }}")
    applies = rename(property_expression(pp.applies))
    pred = rename(property_expression(pp.predicate))
    lines.append(
        f"    function _{prefix}applies() internal view returns (bool) {{\n        return ({applies});\n    }}"
    )
    lines.append(f"    function _{prefix}holds() internal view returns (bool) {{\n        return ({pred});\n    }}")
    return Template(
        id=tid,
        family="llm",
        statement=pp.statement,
        predicate=f"_{prefix}holds()",
        applies=f"_{prefix}applies()",
        economic=pp.economic,
        symbolic=True,
        helpers="\n".join(lines) + "\n",
        init="\n".join(init),
        origin="llm",
    )


# ---- validation (spec 6.3) -------------------------------------------------------------------------------------------

_ERR_LOC = re.compile(r"-->\s*" + re.escape(VALIDATE_FILE) + r":(\d+):\d+")


def validation_contract(ws: Workspace, cands: Sequence[Candidate]) -> tuple[str, dict[int, int]]:
    """The validation test file and, for every generated line, the candidate it belongs to."""
    head = _head(ws) + f"contract QedraValidate is {ws.fixture.name}, QedraBase {{\n" + makeaddr_override(ws)
    owner: dict[int, int] = {}
    out = head
    setup = _setup(ws, symbolic=False, fuzz_targets=False, templates=[c.template for c in cands])
    # attribute each snapshot line of setUp to its candidate
    for line in setup.splitlines(keepends=True):
        lineno = out.count("\n") + 1
        for c in cands:
            if line.strip() and any(line.strip() == x.strip() for x in c.template.init.splitlines()):
                owner[lineno] = c.index
        out += line
    out += "\n" + _accounts_fn(ws) + "\n"
    for c in cands:
        t = c.template
        block = (
            f"    function test_QEDRA_initial_{t.id}() public {{\n"
            f"        if (!({t.applies})) vm.skip(true);\n"
            f'        assertTrue({t.predicate}, "QEDRA:{t.id}");\n    }}\n' + _members([t])
        )
        start = out.count("\n") + 1
        out += block
        for ln in range(start, out.count("\n") + 1):
            owner[ln] = c.index
    out += "}\n"
    return out, owner


@dataclass(frozen=True)
class Checked:
    ok: bool
    applies: bool
    why: str = ""


def validate(  # noqa: PLR0912 - one loop: compile, attribute errors, read results
    ws: Workspace, cands: Sequence[Candidate], run_forge: Callable[[Path], dict[str, dict[str, object]]]
) -> dict[int, Checked]:
    """Compile and run the initial-truth tests. Candidates whose code does not compile are attributed by line."""
    results: dict[int, Checked] = {}
    active = list(cands)
    for _ in range(len(cands) + 1):
        if not active:
            break
        src, owner = validation_contract(ws, active)
        (ws.root / VALIDATE_FILE).write_text(src)
        try:
            res = run_forge(ws.root)
        except ForgeOutputError as e:
            blocks = re.split(r"\n(?=Error \(\d+\)|Error:)", e.stderr or str(e))
            hit: dict[int, list[str]] = {}
            for b in blocks:
                for m in _ERR_LOC.finditer(b):
                    idx = owner.get(int(m.group(1)))
                    if idx is not None:
                        hit.setdefault(idx, []).append(b.strip()[:800])
            if not hit:  # not attributable: every remaining candidate fails with the whole message
                for c in active:
                    results[c.index] = Checked(False, False, f"compile error: {(e.stderr or str(e))[-1500:]}")
                break
            for idx, msgs in hit.items():
                results[idx] = Checked(False, False, "compile error:\n" + "\n".join(msgs)[:2000])
            active = [c for c in active if c.index not in hit]
            continue
        for c in active:
            r = res.get(f"test_QEDRA_initial_{c.template.id}")
            status = None if r is None else r.get("status")
            if status == "Success":
                results[c.index] = Checked(True, True)
            elif status == "Skipped":
                results[c.index] = Checked(False, False, "does not apply to this fixture (applies is false)")
            else:
                reason = (r or {}).get("reason") or "no result"
                results[c.index] = Checked(False, True, f"false right after deployment (setUp): {reason}")
        break
    for c in cands:
        results.setdefault(c.index, Checked(False, False, "not validated (repeated compile failures)"))
    return results


def _forge_runner(solc: str, image: str, timeout_s: float) -> Callable[[Path], dict[str, dict[str, object]]]:
    from qedra.adapters.evm_code.scan import _raw_results  # noqa: PLC0415 - avoid an import cycle

    def run(root: Path) -> dict[str, dict[str, object]]:
        r = forge_test(
            root,
            match_contract="^QedraValidate$",
            image=image,
            timeout_s=timeout_s,
            extra_env={"FOUNDRY_SOLC": solc},
            memory_mb=6144,
        )
        return _raw_results(r.sandbox.stdout)

    return run


def _private_copy(ws: Workspace) -> Workspace:
    dest = Path(tempfile.mkdtemp(prefix="qedra-val-")) / "p"
    shutil.copytree(ws.root, dest, symlinks=True, ignore=shutil.ignore_patterns("out", "cache"))
    return Workspace(dest, ws.fixture, ws.fixture_source, ws.pragma)


def propose_properties(
    client: LLMClient,
    ws: Workspace,
    inputs: dict[str, str],
    *,
    solc: str,
    image: str,
    timeout_s: float = 900.0,
    run_forge: Callable[[Path], dict[str, dict[str, object]]] | None = None,
) -> ProposalReport:
    """Ask for properties, validate them, repair failures once (cheap, then strong), return the survivors.

    ``inputs`` holds the prompt values: ``sources``, ``fixture``, ``library`` (the library properties already checked).
    """
    report = ProposalReport()
    runner = run_forge or _forge_runner(solc, image, timeout_s)
    vws = _private_copy(ws)
    try:
        _propose(client, vws, inputs, runner, report)
    finally:
        shutil.rmtree(vws.root.parent, ignore_errors=True)
    return report


def _propose(  # noqa: PLR0912 - propose, validate, repair ladder
    client: LLMClient,
    vws: Workspace,
    inputs: dict[str, str],
    runner: Callable[[Path], dict[str, dict[str, object]]],
    report: ProposalReport,
) -> None:
    try:
        proposal = client.call(
            "propose_properties", {**inputs, "max_properties": str(MAX_PROPERTIES)}, Proposal, "strong"
        )
    except LLMError as e:
        report.llm_error = f"{e.kind}: {e.detail}"
        return

    pending: dict[int, tuple[ProposedProperty, str]] = {}  # index -> (proposal, error to repair)
    cands: list[Candidate] = []
    seen: set[str] = set()
    for k, pp in enumerate(proposal.properties[:MAX_PROPERTIES], start=1):
        if pp.id in seen:
            report.dropped.append((pp.id, "duplicate id"))
            continue
        seen.add(pp.id)
        try:
            cands.append(Candidate(k, pp, to_template(pp, k)))
        except GuardError as e:
            pending[k] = (pp, f"rejected before compilation: {e}")
    checked = validate(vws, cands, runner)
    for c in cands:
        ch = checked[c.index]
        if ch.ok:
            report.accepted.append(c.template)
        elif not ch.applies and ch.why.startswith("does not apply"):
            report.dropped.append((c.proposed.id, ch.why))
        else:
            pending[c.index] = (c.proposed, ch.why)

    for tier in REPAIR_LADDER:
        if not pending:
            break
        failed = [{"index": k, "property": pp.model_dump(), "error": why} for k, (pp, why) in sorted(pending.items())]
        try:
            fixed = client.call("repair_properties", {**inputs, "failed": json.dumps(failed, indent=1)}, Proposal, tier)
        except LLMError as e:
            report.llm_error = f"repair ({tier}) {e.kind}: {e.detail}"
            break
        by_id = {pp.id: pp for pp in fixed.properties}
        round_cands: list[Candidate] = []
        for k, (pp, _) in list(pending.items()):
            new = by_id.get(pp.id)
            if new is None:
                continue
            try:
                round_cands.append(Candidate(k, new, to_template(new, k)))
            except GuardError as e:
                pending[k] = (new, f"rejected before compilation: {e}")
        checked = validate(vws, round_cands, runner)
        for c in round_cands:
            ch = checked[c.index]
            if ch.ok:
                report.accepted.append(c.template)
                report.repaired.append(c.template.id)
                pending.pop(c.index)
            else:
                pending[c.index] = (c.proposed, ch.why)
    for _, (pp, why) in sorted(pending.items()):
        report.dropped.append((pp.id, why[:500]))
