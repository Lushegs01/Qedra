"""Verify benchmark harness (M5 baseline, later M6 and M12): scan each contract case and score it mechanically.

For every case:

1. **Scan** the vulnerable project *without* the exploit (public cases: upstream without our exploit diff;
   authored cases: the stored project, whose exploit test is stripped from the fixture like every test).
2. **Found** (recall, spec section 11): some property is VIOLATED with a reproducing PoC on the vulnerable code,
   and the same PoC *passes* on the patched project. A PoC that also fails on the patched code shows a real
   property violation that the case's fix does not address; it is reported, not counted as finding the bug.
3. **Post-exploit check**: the case's own exploit test runs inside a harness, then each template's property is
   asserted. A property the known exploit breaks, but which the scan reported PROVEN, is classified with
   :meth:`Scope.covers` against the case's ground-truth requirement: inside the scope it is a FALSE PROVEN
   (release blocker), outside it is a scope gap. If the check cannot run, the PROVEN is ``unclassified`` and
   the gate treats it as failing: nothing is assumed safe.

No step needs a human. Held-out cases are never opened here unless ``split="held_out"`` is passed (M12 only).
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from qedra.adapters.evm_code import attack as attack_mod
from qedra.adapters.evm_code.attack import TEST_NAME as ATTACK_TEST
from qedra.adapters.evm_code.foundry import ForgeOutputError, forge_test
from qedra.adapters.evm_code.harness import POST_FILE, post_exploit_harness, prepare_workspace
from qedra.adapters.evm_code.ingest import ContractDef, ContractModel, IngestError, fixture_source_for_harness, ingest
from qedra.adapters.evm_code.scan import ScanConfig, ScanReport, _raw_results, replay_pocs, scan_fixture
from qedra.adapters.evm_code.templates import Template
from qedra.adapters.evm_code.verify import LLMSettings, scan_with_llm
from qedra.bench.fetch import FETCHED, SOURCES, fetch
from qedra.bench.reproduce import AUTHORED_FOUNDRY_TOML, SOLC_FOR, _apply
from qedra.bench.schema import ContractCase, Corpus, load_contract_case
from qedra.bench.split import select
from qedra.core.llm.client import client_from_env
from qedra.core.models.scope import BugRequirement, Scope
from qedra.core.models.verdict import Outcome
from qedra.sandbox.docker import remove_tree

CASES = Path(__file__).resolve().parents[2] / "bench" / "cases" / "contracts"


@dataclass
class PropertyRow:
    template: str
    applies: bool | None
    outcome: str
    unknown_reason: str | None
    checker: str
    detail: str
    scope: dict[str, Any] | None = None
    poc_steps: int | None = None
    poc_passes_on_patched: bool | None = None  # only for VIOLATED rows
    broken_by_exploit: bool | None = None  # post-exploit check; None: not applicable or could not run
    classification: str | None = None  # PROVEN rows: unrelated | false_proven | scope_gap | unclassified
    origin: str = "library"  # library | llm (proposed property) | attack_search


@dataclass
class CaseResult:
    case: str
    category: str
    economic: bool
    origin: str
    fixture: str = ""
    found: bool = False
    found_by: list[str] = field(default_factory=list)
    case_outcome: str = "UNKNOWN"  # VIOLATED (found) | PROVEN | UNKNOWN, see summarise()
    rows: list[PropertyRow] = field(default_factory=list)
    post_exploit_error: str | None = None
    error: str | None = None
    seconds: float = 0.0
    cost_usd: str = "0"
    llm: dict[str, Any] | None = None  # the LLM stages' report (M6); None in a templates-only run


# ---- projects --------------------------------------------------------------------------------------------------------


def _projects(case: ContractCase, case_dir: Path, tmp: Path) -> tuple[Path, Path, Path, str, str, str]:
    """(scan project, patched project, exploit project, test path, exploit test name, solc)."""
    scan = tmp / "scan"
    if case.upstream is not None:
        shutil.copytree(fetch(SOURCES[case.upstream.source], FETCHED), scan,
                        ignore=shutil.ignore_patterns(".git", "out", "cache"))  # fmt: skip
        test_path, test_name, solc = case.upstream.test_path, case.upstream.test_name, SOLC_FOR[case.upstream.source]
    else:
        assert case.authored is not None  # noqa: S101 - enforced by the schema
        shutil.copytree(case_dir / "project", scan, ignore=shutil.ignore_patterns("out", "cache"))
        (scan / "foundry.toml").write_text(AUTHORED_FOUNDRY_TOML)
        test_path, test_name, solc = case.authored.test_path, case.authored.test_name, SOLC_FOR[case.authored.solc]
    patched = tmp / "patched"
    shutil.copytree(scan, patched)
    _apply(patched, case_dir / case.patch_diff)
    exploit = tmp / "exploit"
    shutil.copytree(scan, exploit)
    if case.exploit_diff is not None:
        _apply(exploit, case_dir / case.exploit_diff)
    return scan, patched, exploit, test_path, test_name, solc


def _fixture(model: ContractModel, test_path: str, test_name: str) -> ContractDef:
    cands = [c for c in model.fixtures() if c.source == test_path and c.fn(test_name) is not None]
    if len(cands) != 1:
        raise IngestError(f"expected one fixture in {test_path} with {test_name}, found {[c.name for c in cands]}")
    return cands[0]


# ---- checks ----------------------------------------------------------------------------------------------------------


def _patched_replay(
    report: ScanReport, patched: Path, test_path: str, test_name: str, cfg: ScanConfig
) -> dict[str, bool]:
    """PoC test name -> passes on the patched project (a found attack: it no longer profits there)."""
    pocs = [r.poc for r in report.results if r.poc is not None and r.verdict.outcome is Outcome.VIOLATED]
    attacks = [r.attack_source for r in report.results
               if r.attack_source is not None and r.verdict.outcome is Outcome.VIOLATED]  # fmt: skip
    if not pocs and not attacks:
        return {}
    model = ingest(patched, solc=cfg.solc, image=cfg.image, paths=(test_path,))
    fx = _fixture(model, test_path, test_name)
    fs = fixture_source_for_harness(fx, (patched / fx.source).read_bytes())
    ws = prepare_workspace(patched, Path(tempfile.mkdtemp(prefix="qedra-patched-")) / "p", fx, fs, model.sources)
    result = {name: r.passed for name, r in replay_pocs(ws, pocs, cfg).items()} if pocs else {}
    for src in attacks:
        outcome, _ = attack_mod.replay(ws.root, src, attack_mod.forge_runner(cfg.solc, cfg.image, cfg.forge_timeout_s))
        result[ATTACK_TEST] = outcome in {"no_profit", "reverted"}
    return result


def _post_exploit(
    exploit: Path, test_path: str, test_name: str, cfg: ScanConfig
) -> tuple[dict[str, bool | None], list[str]]:
    """Template id -> the known exploit breaks its property (None: template does not apply).

    Each property runs as its own test, so one that fails outside its property is left out (its PROVEN stays
    unclassified) and reported in the second value instead of voiding the others (seen in the M6 Gemini run)."""
    model = ingest(exploit, solc=cfg.solc, image=cfg.image, paths=(test_path,))
    fx = _fixture(model, test_path, test_name)
    fn = fx.fn(test_name)
    assert fn is not None  # noqa: S101 - _fixture checked it
    fs = fixture_source_for_harness(fx, (exploit / fx.source).read_bytes(), keep=(test_name,))
    ws = prepare_workspace(exploit, Path(tempfile.mkdtemp(prefix="qedra-post-")) / "p", fx, fs, model.sources)
    (ws.root / POST_FILE).write_text(post_exploit_harness(ws, cfg.templates, test_name,
                                                          external=fn.visibility == "external"))  # fmt: skip
    run = forge_test(ws.root, match_contract="^QedraPostExploit$", image=cfg.image, timeout_s=cfg.forge_timeout_s,
                     extra_env={"FOUNDRY_SOLC": cfg.solc}, seed=cfg.seed, memory_mb=6144)  # fmt: skip
    return post_results(_raw_results(run.sandbox.stdout), cfg.templates)


def post_results(res: dict[str, Any], templates: tuple[Template, ...]) -> tuple[dict[str, bool | None], list[str]]:
    """Read the post-exploit harness's per-test results (see ``_post_exploit``)."""
    out: dict[str, bool | None] = {}
    problems: list[str] = []
    for t in templates:
        r = res.get(f"test_QEDRA_post_{t.id}")
        if r is None:
            raise ForgeOutputError(f"post-exploit check did not report {t.id}")
        reason = str(r.get("reason") or "")
        if r["status"] == "Skipped":
            out[t.id] = None
        elif r["status"] == "Success":
            out[t.id] = False
        elif f"QEDRA:{t.id}" in reason:
            out[t.id] = True
        else:  # the exploit failed inside this property's own test: no conclusion for it, the others stand
            problems.append(f"post-exploit run of {t.id} failed outside the property: {reason[:300]}")
    return out, problems


@contextmanager
def _scratch(root: Path) -> Iterator[None]:
    """Route every ``tempfile`` directory made while checking one case under ``root`` (removed with the case).

    Cases run one per worker process, so the process-wide ``tempfile.tempdir`` is safe to switch here.
    """
    root.mkdir(parents=True, exist_ok=True)
    saved = tempfile.tempdir
    tempfile.tempdir = str(root)
    try:
        yield
    finally:
        tempfile.tempdir = saved
        remove_tree(root)  # sandbox-written files a non-root user cannot delete directly


def check_case(
    case_id: str, cfg_kwargs: dict[str, Any] | None = None, budget_s: float = 3600.0, llm: dict[str, Any] | None = None
) -> CaseResult:
    """``llm``: None for templates only; else ``budget_usd``, ``propose``, ``attack``, ``attack_rounds``, ``fix``."""
    case_dir = CASES / case_id
    case = load_contract_case(case_dir)
    res = CaseResult(case.id, case.category, case.economic, case.origin)
    start = time.monotonic()
    with (
        tempfile.TemporaryDirectory(prefix=f"qedra-verify-{case.id}-", ignore_cleanup_errors=True) as tmp_s,
        _scratch(Path(tmp_s) / "t"),
    ):
        try:
            scan, patched, exploit, test_path, test_name, solc = _projects(case, case_dir, Path(tmp_s))
            cfg = ScanConfig(solc=solc, **(cfg_kwargs or {}))
            model = ingest(scan, solc=solc, image=cfg.image, paths=(test_path,))
            fx = _fixture(model, test_path, test_name)
            res.fixture = fx.name
            accepted: tuple[Template, ...] = ()
            if llm is None:
                report = scan_fixture(scan, model, fx, cfg, budget_s=budget_s)
            else:
                client = client_from_env(Decimal(str(llm["budget_usd"])))
                settings = LLMSettings(propose=llm["propose"], attack=llm["attack"], attack_rounds=llm["attack_rounds"],
                                       fix=llm["fix"], strip_comments=True)  # fmt: skip
                report, stages = scan_with_llm(scan, model, fx, cfg, client, settings, budget_s=budget_s)
                if stages is not None:
                    res.llm = stages.to_json()
                    accepted = tuple(stages.proposal.accepted) if stages.proposal else ()
            res.cost_usd = str(report.cost_usd)
            on_patched = _patched_replay(report, patched, test_path, test_name, cfg)
        except Exception as e:
            res.error = f"{type(e).__name__}: {e}"[:2000]
            res.seconds = time.monotonic() - start
            return res
        broken: dict[str, bool | None] = {}
        try:
            broken, problems = _post_exploit(exploit, test_path, test_name,
                                             replace(cfg, templates=cfg.templates + accepted))  # fmt: skip
            if problems:
                res.post_exploit_error = "; ".join(problems)[:2000]
        except Exception as e:
            res.post_exploit_error = f"{type(e).__name__}: {e}"[:2000]
    for r in report.results:
        v = r.verdict
        reason = v.unknown_reason.value if v.unknown_reason else None
        row = PropertyRow(r.template.id, r.applies, v.outcome.value, reason,
                          r.checker, v.detail[:600], scope=v.scope.model_dump(mode="json") if v.scope else None,
                          poc_steps=len(r.poc.steps) if r.poc else None,
                          broken_by_exploit=broken.get(r.template.id), origin=r.template.origin)  # fmt: skip
        if v.outcome is Outcome.VIOLATED and (r.poc is not None or r.attack_source is not None):
            key = r.poc.test_name if r.poc is not None else ATTACK_TEST
            row.poc_passes_on_patched = on_patched.get(key, False)
            if row.poc_passes_on_patched:
                res.found_by.append(r.template.id)
        if v.outcome is Outcome.PROVEN:
            assert v.scope is not None  # noqa: S101 - Verdict enforces it
            known = r.template.id in broken  # left out when its post-exploit test could not conclude
            row.classification = classify_proven(v.scope, case.ground_truth.requirement,
                                                 broken[r.template.id] if known else None, checked=known)  # fmt: skip
        res.rows.append(row)
    res.found = bool(res.found_by)
    res.case_outcome = _case_outcome(res)
    res.seconds = time.monotonic() - start
    return res


def classify_proven(scope: Scope, requirement: BugRequirement, broken: bool | None, *, checked: bool) -> str:
    """Spec section 11 for one PROVEN on a vulnerable case.

    ``broken``: the case's known exploit violates this property (post-exploit check). ``checked`` is False when
    that check could not run; the PROVEN is then ``unclassified``, which the gate counts as a failure.
    """
    if not checked:
        return "unclassified"
    if not broken:  # the known exploit leaves this property intact (or it does not apply after the exploit)
        return "unrelated"
    return "false_proven" if scope.covers(requirement) else "scope_gap"


def _case_outcome(res: CaseResult) -> str:
    """Case-level outcome for the section 11 counts (D-089): VIOLATED if the bug was found; PROVEN if every
    applicable property was PROVEN (the bug was then missed by a proof); otherwise UNKNOWN."""
    if res.found:
        return "VIOLATED"
    applicable = [r for r in res.rows if r.applies]
    if applicable and all(r.outcome == Outcome.PROVEN.value for r in applicable):
        return "PROVEN"
    return "UNKNOWN"


# ---- summary ---------------------------------------------------------------------------------------------------------


def summarise(results: list[CaseResult]) -> dict[str, Any]:
    def rate(xs: list[CaseResult]) -> dict[str, Any]:
        found = sum(r.found for r in xs)
        return {"found": found, "cases": len(xs), "recall": round(found / len(xs), 4) if xs else None}

    rows = [row for r in results for row in r.rows]
    classes = Counter(row.classification for row in rows if row.classification)
    costs = [Decimal(r.cost_usd) for r in results]

    def found_by(r: CaseResult, origins: set[str]) -> bool:
        origin = {row.template: row.origin for row in r.rows}
        return any(origin.get(t, "library") in origins for t in r.found_by)

    def rate_by(xs: list[CaseResult], origins: set[str]) -> dict[str, Any]:
        found = sum(found_by(r, origins) for r in xs)
        return {"found": found, "cases": len(xs), "recall": round(found / len(xs), 4) if xs else None}

    econ = [r for r in results if r.economic]
    llm = [r.llm for r in results if r.llm]
    return {
        "recall_overall": rate(results),
        "recall_economic": rate([r for r in results if r.economic]),
        "recall_public": rate([r for r in results if r.origin == "public"]),
        "recall_authored": rate([r for r in results if r.origin == "authored"]),
        "case_outcomes": dict(Counter(r.case_outcome for r in results)),
        "property_outcomes": dict(Counter(row.outcome for row in rows)),
        "property_outcomes_applicable": dict(Counter(row.outcome for row in rows if row.applies)),
        "unknown_reasons": dict(Counter(row.unknown_reason for row in rows if row.outcome == "UNKNOWN")),
        "proven_classification": dict(classes),
        "false_proven": classes.get("false_proven", 0),
        "scope_gaps": classes.get("scope_gap", 0),
        "unclassified_proven": classes.get("unclassified", 0),
        "violated_not_fixed_by_patch": sum(1 for row in rows if row.poc_passes_on_patched is False),
        "bugs_expressible_by_a_template": sum(1 for r in results if any(row.broken_by_exploit for row in r.rows)),
        "case_errors": [r.case for r in results if r.error],
        "post_exploit_errors": [r.case for r in results if r.post_exploit_error],
        "median_seconds_per_case": round(statistics.median(r.seconds for r in results), 1) if results else None,
        # what each source of properties found on its own (a case can be found by several)
        "recall_library_templates": rate_by(results, {"library"}),
        "recall_economic_library_templates": rate_by(econ, {"library"}),
        "recall_llm_only": {
            "found": sum(found_by(r, {"llm", "attack_search"}) and not found_by(r, {"library"}) for r in results),
            "cases": len(results),
        },
        "found_by_origin": dict(Counter(row.origin for r in results for row in r.rows if row.template in r.found_by)),
        "total_cost_usd": str(sum(costs, Decimal(0))),
        "median_cost_usd": str(statistics.median(costs)) if costs else "0",
        "max_cost_usd": str(max(costs)) if costs else "0",
        "budget_exhausted_cases": [r.case for r in results if r.llm and r.llm.get("budget_exhausted")],
        "llm_stage_skipped": [r.case for r in results if r.llm and r.llm.get("skipped")],
        "llm_properties_accepted": sum(len((x.get("proposal") or {}).get("accepted", [])) for x in llm),
        "llm_properties_dropped": sum(len((x.get("proposal") or {}).get("dropped", [])) for x in llm),
        "attack_search_runs": sum(1 for x in llm if x.get("attack")),
        "attack_search_found": sum(1 for x in llm if (x.get("attack") or {}).get("found")),
        "fixes_attempted": sum(len(x.get("fixes", [])) for x in llm),
        "fixes_stopping_the_poc": sum(1 for x in llm for f in x.get("fixes", []) if f.get("poc_passes")),
        "fixes_verified": sum(1 for x in llm for f in x.get("fixes", []) if f.get("verified")),
    }


def quota_hit(r: CaseResult) -> bool:
    """The provider's daily quota ran out during this case: its LLM stages did not run in full, so it is not a
    measurement. It is left out of the results and rerun with ``--resume`` after the quota resets (D-159)."""
    return "quota_exhausted" in json.dumps(r.llm or {}) or "quota_exhausted" in (r.error or "")


def case_from_json(d: dict[str, Any]) -> CaseResult:
    rows = [PropertyRow(**row) for row in d.get("rows", [])]
    return CaseResult(**{**d, "rows": rows})


def _write(out: Path, split: str, config: dict[str, Any], results: list[CaseResult], complete: bool) -> dict[str, Any]:
    doc = {"split": split, "complete": complete, "config": config, "summary": summarise(results),
           "cases": [asdict(r) for r in results]}  # fmt: skip
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True))
    tmp.replace(out)
    return doc


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0915 - argument parsing plus one resumable run loop
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", default="dev", choices=["dev", "held_out"])
    ap.add_argument("--cases", nargs="*", help="subset of case ids (default: the whole split)")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--budget-s", type=float, default=3600.0)
    ap.add_argument("--halmos-timeout-s", type=float, default=600.0)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--llm", action="store_true", help="run the M6 LLM stages (spends money; needs a provider key)")
    ap.add_argument("--llm-budget-usd", default="2", help="per-case ceiling (rule 13 default $2)")
    ap.add_argument("--attack-rounds", type=int, default=3)
    ap.add_argument("--no-propose", action="store_true")
    ap.add_argument("--no-attack", action="store_true")
    ap.add_argument("--no-fix", action="store_true")
    ap.add_argument("--resume", action="store_true", help="keep finished cases in --out; run the rest (same config)")
    a = ap.parse_args(argv)
    llm = None
    if a.llm:
        llm = {"budget_usd": a.llm_budget_usd, "propose": not a.no_propose, "attack": not a.no_attack,
               "attack_rounds": a.attack_rounds, "fix": not a.no_fix}  # fmt: skip
    ids = list(select(Corpus.CONTRACTS, a.split))
    if a.cases:
        unknown = set(a.cases) - set(ids)
        if unknown:
            ap.error(f"not in the {a.split} split: {sorted(unknown)}")
        ids = [c for c in ids if c in a.cases]
    config = {"budget_s": a.budget_s, "halmos_timeout_s": a.halmos_timeout_s, "jobs": a.jobs, "llm": llm,
              "llm_models": llm_models() if llm else None,
              "scan_defaults": {k: str(v) for k, v in asdict(ScanConfig(solc="-")).items() if k != "templates"},
              "templates": [t.id for t in ScanConfig(solc="-").templates]}  # fmt: skip
    results: list[CaseResult] = []
    if a.resume and a.out.exists():
        prev = json.loads(a.out.read_text())
        if prev.get("split") != a.split or prev.get("config") != config:
            ap.error("--resume needs the same split and configuration as the run in --out")
        results = [c for c in map(case_from_json, prev["cases"]) if c.case in ids and not quota_hit(c)]
        print(f"resuming: {len(results)} case(s) already done", flush=True)
    done = {r.case for r in results}
    todo = [c for c in ids if c not in done]
    stopped = False
    with ProcessPoolExecutor(max_workers=a.jobs) as pool:
        kw = {"halmos_timeout_s": a.halmos_timeout_s}
        futures: list[Future[CaseResult]] = [pool.submit(check_case, c, kw, a.budget_s, llm) for c in todo]
        for f in futures:
            if f.cancelled():
                continue
            r = f.result()
            if quota_hit(r):
                if not stopped:
                    print(f"{r.case:36} provider daily quota spent: stopping; rerun with --resume after it resets",
                          flush=True)  # fmt: skip
                    for g in futures:
                        g.cancel()  # cases not yet started; ones already running finish and are checked too
                stopped = True
                continue
            results.append(r)
            print(f"{r.case:36} {r.case_outcome:9} found_by={r.found_by} {r.seconds:7.0f}s ${r.cost_usd}"
                  f"{' ERROR ' + r.error[:120] if r.error else ''}", flush=True)  # fmt: skip
            _write(a.out, a.split, config, results, complete=False)
    complete = {r.case for r in results} >= set(ids)
    doc = _write(a.out, a.split, config, results, complete=complete)
    print(json.dumps(doc["summary"], indent=2))
    if not complete:
        print(f"incomplete: {len(ids) - len(results)} case(s) left; rerun with --resume", flush=True)
        return 3
    return 0


def llm_models() -> dict[str, str]:
    """Which models the LLM stages ran on, recorded with every result (results are reported as that model's)."""
    import os  # noqa: PLC0415

    from qedra.core.llm.client import tiers_from_env  # noqa: PLC0415

    tiers, _ = tiers_from_env(os.environ)
    return {"provider": os.environ.get("QEDRA_LLM_PROVIDER", "anthropic"), **{t: c.model for t, c in tiers.items()}}


if __name__ == "__main__":
    sys.exit(main())
