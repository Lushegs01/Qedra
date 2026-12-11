"""Qedra Verify with the LLM proposer (M6): proposals, then the deterministic checkers, then attack search and fixes.

Order of a scan:

1. the model proposes properties; each is validated (compiles, true at deployment) and repaired once at most;
2. library templates and accepted proposals go through the same checkers (:func:`scan_fixture`);
3. if no economic property was violated, the model searches for a profitable attack, checked by Foundry;
4. for the first finding, the model proposes a fix, which is applied to a copy and re-checked.

Every LLM output is a hypothesis; every verdict comes from Foundry, Halmos or replay. The run's LLM budget is enforced
by the client (Rule 13). When the budget runs out, the stages it stopped are recorded as ``budget_exhausted``.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from qedra.adapters.evm_code import attack as attack_mod
from qedra.adapters.evm_code.attack import ATTACK_FILE, PROFIT, TEST_NAME, AttackReport
from qedra.adapters.evm_code.fix import Edit, FixReport, propose_and_verify, verify_fix
from qedra.adapters.evm_code.harness import POC_FILE, prepare_workspace
from qedra.adapters.evm_code.ingest import ContractDef, ContractModel, fixture_source_for_harness, ingest
from qedra.adapters.evm_code.llm_inputs import InputTooLarge, _is_project_source, fixture_view, source_bundle
from qedra.adapters.evm_code.proposer import ProposalReport, propose_properties
from qedra.adapters.evm_code.scan import PropertyResult, ScanConfig, ScanReport, replay_pocs, scan_fixture
from qedra.adapters.evm_code.templates import BY_ID, Template
from qedra.core.llm.client import LLMClient
from qedra.core.models.evidence import FoundryTestCounterexample
from qedra.core.models.verdict import Outcome, Verdict


@dataclass(frozen=True)
class LLMSettings:
    propose: bool = True
    attack: bool = True
    attack_rounds: int = 3
    fix: bool = True
    strip_comments: bool = False  # the benchmark sets True for every case (D-098)


@dataclass
class LLMStages:
    proposal: ProposalReport | None = None
    attack: AttackReport | None = None
    fixes: list[FixReport] = field(default_factory=list)
    skipped: str | None = None  # why the LLM stages did not run at all
    ledger: dict[str, Any] = field(default_factory=dict)
    budget_exhausted: bool = False

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "skipped": self.skipped,
            "ledger": self.ledger,
            "budget_exhausted": self.budget_exhausted,
        }
        if self.proposal is not None:
            out["proposal"] = {
                "accepted": [
                    {"id": t.id, "statement": t.statement, "economic": t.economic} for t in self.proposal.accepted
                ],
                "dropped": self.proposal.dropped,
                "repaired": self.proposal.repaired,
                "llm_error": self.proposal.llm_error,
            }
        if self.attack is not None:
            out["attack"] = {
                "found": self.attack.found,
                "llm_error": self.attack.llm_error,
                "rounds": [asdict(r) for r in self.attack.rounds],
            }
        out["fixes"] = [{**asdict(f), "verified": f.verified} for f in self.fixes]
        return out


def _inputs(project: Path, model: ContractModel, fixture: ContractDef, strip: bool) -> dict[str, str]:
    return {
        "sources": source_bundle(project, model, strip=strip),
        "fixture": fixture_view(fixture, (project / fixture.source).read_bytes(), strip=strip),
    }


def _attack_result(report: ScanReport, src: str, cfg: ScanConfig, feedback: str) -> PropertyResult | None:
    """The shipped evidence: the attack file, run once more in the scan's own workspace."""
    assert report.workspace is not None  # noqa: S101 - scan_fixture always sets it on a completed scan
    outcome, fb = attack_mod.replay(
        report.workspace, src, attack_mod.forge_runner(cfg.solc, cfg.image, cfg.forge_timeout_s)
    )
    if outcome != "profit":  # did not reproduce in the shipped file: no finding (Rule 3)
        return None
    cx = FoundryTestCounterexample(
        test_file=ATTACK_FILE,
        test_name=TEST_NAME,
        replay_command=("forge", "test", "--match-contract", "^QedraAttack$", "--match-test", f"^{TEST_NAME}\\("),
        reproduced=True,
        attacker_profit=feedback[:500],
    )
    v = Verdict(
        subject=PROFIT.id,
        outcome=Outcome.VIOLATED,
        evidence=cx,
        detail=f"found by LLM attack search, checked by Foundry: {fb}",
    )
    return PropertyResult(PROFIT, True, v, "llm-attack-search", attack_source=src)


def scan_with_llm(  # noqa: PLR0917 - mirrors scan_fixture plus the LLM client
    project: Path,
    model: ContractModel,
    fixture: ContractDef,
    cfg: ScanConfig,
    client: LLMClient | None,
    settings: LLMSettings = LLMSettings(),
    *,
    budget_s: float = 3600.0,
) -> tuple[ScanReport, LLMStages | None]:
    if client is None:
        return scan_fixture(project, model, fixture, cfg, budget_s=budget_s), None
    stages = LLMStages()
    try:
        inputs = _inputs(project, model, fixture, settings.strip_comments)
    except (InputTooLarge, ValueError) as e:
        stages.skipped = str(e)
        report = scan_fixture(project, model, fixture, cfg, budget_s=budget_s)
        return report, stages
    library = "\n".join(f"- {t.id}: {t.statement}" for t in cfg.templates)

    accepted: tuple[Template, ...] = ()
    if settings.propose:
        fs = fixture_source_for_harness(fixture, (project / fixture.source).read_bytes())
        ws = prepare_workspace(project, Path(tempfile.mkdtemp(prefix="qedra-prop-")) / "p", fixture, fs, model.sources)
        stages.proposal = propose_properties(
            client, ws, {**inputs, "library": library}, solc=cfg.solc, image=cfg.image, timeout_s=cfg.forge_timeout_s
        )
        accepted = tuple(stages.proposal.accepted)
    report = scan_fixture(project, model, fixture, replace(cfg, templates=cfg.templates + accepted), budget_s=budget_s)

    economic_hit = any(r.verdict.outcome is Outcome.VIOLATED and r.template.economic for r in report.results)
    if settings.attack and not economic_hit and report.workspace is not None:
        props = "\n".join(f"- {r.template.statement}" for r in report.results if r.applies)
        fs = fixture_source_for_harness(fixture, (project / fixture.source).read_bytes())
        ws = prepare_workspace(
            project, Path(tempfile.mkdtemp(prefix="qedra-atk-ws-")) / "p", fixture, fs, model.sources
        )
        stages.attack = attack_mod.search(
            client,
            ws,
            {**inputs, "properties": props or "(none)"},
            rounds=settings.attack_rounds,
            run_forge=attack_mod.forge_runner(cfg.solc, cfg.image, cfg.forge_timeout_s),
        )
        if stages.attack.source is not None:
            hit = _attack_result(report, stages.attack.source, cfg, stages.attack.rounds[-1].feedback)
            if hit is not None:
                report = replace(report, results=(*report.results, hit))

    if settings.fix:
        stages.fixes = _fixes(client, project, model, fixture, cfg, report, inputs)
    stages.ledger = client.ledger.summary()
    stages.budget_exhausted = any(c.outcome == "budget_exhausted" for c in client.ledger.calls)
    return replace(report, cost_usd=client.ledger.cost_usd), stages


def _fixes(  # noqa: PLR0917
    client: LLMClient,
    project: Path,
    model: ContractModel,
    fixture: ContractDef,
    cfg: ScanConfig,
    report: ScanReport,
    inputs: dict[str, str],
) -> list[FixReport]:
    hits = [r for r in report.results if r.verdict.outcome is Outcome.VIOLATED]
    hits.sort(key=lambda r: not r.template.economic)
    if not hits or report.workspace is None:
        return []
    r = hits[0]
    poc_src = r.attack_source or (report.workspace / POC_FILE).read_text()
    allowed = {s for s in model.sources if _is_project_source(s)}
    return [
        propose_and_verify(
            client,
            project,
            inputs,
            finding=r.template.id,
            statement=r.template.statement,
            poc_source=poc_src,
            allowed=allowed,
            recheck=make_recheck(fixture, cfg, r),
        )
    ]


def make_recheck(
    fixture: ContractDef, cfg: ScanConfig, r: PropertyResult
) -> Callable[[Path], tuple[bool, bool, str, str]]:
    """The fix re-check for finding ``r``: rebuild, replay the finding's PoC, re-run the property's checkers."""

    def recheck(fixed: Path) -> tuple[bool, bool, str, str]:
        m2 = ingest(fixed, solc=cfg.solc, image=cfg.image, paths=(fixture.source,))
        fx2 = m2.named(fixture.name, fixture.source)
        fs2 = fixture_source_for_harness(fx2, (fixed / fx2.source).read_bytes())
        ws2 = prepare_workspace(fixed, Path(tempfile.mkdtemp(prefix="qedra-fixchk-")) / "p", fx2, fs2, m2.sources)
        if r.attack_source is not None:
            outcome, _ = attack_mod.replay(
                ws2.root, r.attack_source, attack_mod.forge_runner(cfg.solc, cfg.image, cfg.forge_timeout_s)
            )
            passes = outcome in {"no_profit", "reverted"}
            prop = BY_ID["no_free_lunch"]  # the checkable property closest to attacker-profit
        else:
            assert r.poc is not None  # noqa: S101 - template findings always carry their PoC
            passes = replay_pocs(ws2, [r.poc], cfg)[r.poc.test_name].passed
            prop = r.template
        again = scan_fixture(fixed, m2, fx2, replace(cfg, templates=(prop,)))
        v = again.results[0].verdict
        return True, passes, v.outcome.value, f"{prop.id}: {v.detail[:400]}"

    return recheck


def verify_supplied_fix(  # noqa: PLR0917 - mirrors scan_fixture plus the fix
    project: Path,
    model: ContractModel,
    fixture: ContractDef,
    cfg: ScanConfig,
    report: ScanReport,
    edits: list[Edit],
    explanation: str,
) -> FixReport | None:
    """Verify a fix a person supplies (no LLM) against the scan's first VIOLATED finding, economic ones first."""
    hits = sorted(
        (r for r in report.results if r.verdict.outcome is Outcome.VIOLATED), key=lambda r: not r.template.economic
    )
    if not hits:
        return None
    allowed = {s for s in model.sources if _is_project_source(s)}
    return verify_fix(project, edits, explanation, finding=hits[0].template.id, allowed=allowed,
                      recheck=make_recheck(fixture, cfg, hits[0]))  # fmt: skip
