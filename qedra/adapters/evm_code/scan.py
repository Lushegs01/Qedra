"""Verify scan, templates only (spec 6.2-6.6, M5): fuzz, prove, reproduce.

For each template that applies to the fixture:

1. Foundry invariant fuzzing with the attacker model (``QedraHarness``). A counterexample is a *candidate*.
2. Every candidate becomes a PoC test ``test_QEDRA_<template>`` that asserts the property. It is run on its own;
   only a PoC that fails with the property's own assertion makes the result VIOLATED (rule 3).
3. Templates the fuzzer did not break are checked with Halmos over 1..n symbolic attacker transactions. A PASS is
   PROVEN with a :class:`Scope` that states exactly what was explored (D-078); a Halmos counterexample goes through
   step 2 like a fuzz one; anything else is UNKNOWN with a reason.

A fuzzing pass on its own is never PROVEN. Nothing is ever reported as passing for a template that does not apply.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE, ForgeOutputError, forge_test
from qedra.adapters.evm_code.halmos import (
    HALMOS_VERSION,
    SOLVER,
    HalmosConfig,
    HalmosExit,
    HalmosOutputError,
    _tool_message,
    halmos_test,
)
from qedra.adapters.evm_code.harness import (
    POC_FILE,
    Poc,
    Step,
    SymPlan,
    Workspace,
    fuzz_harness,
    poc_contract,
    poc_from_model,
    prepare_workspace,
    sym_harness,
    sym_plan,
    sym_values,
)
from qedra.adapters.evm_code.ingest import ContractDef, ContractModel, IngestError, fixture_source_for_harness
from qedra.adapters.evm_code.templates import TEMPLATES, Template
from qedra.core.models.evidence import FoundryTestCounterexample, ProofCertificate
from qedra.core.models.scope import Assumption, Scope
from qedra.core.models.verdict import Outcome, UnknownReason, Verdict

ATTACKER_ETH = 1_000_000 * 10**18  # QedraBase.ATTACKER_ETH


@dataclass(frozen=True)
class ScanConfig:
    solc: str
    invariant_runs: int = 512
    invariant_depth: int = 24
    seed: str = "0x51ed"
    seq_lengths: tuple[int, ...] = (1, 2)
    halmos: HalmosConfig = field(default_factory=lambda: HalmosConfig(loop=2))
    halmos_timeout_s: float = 600.0
    forge_timeout_s: float = 1500.0
    image: str = ANALYSER_IMAGE
    templates: tuple[Template, ...] = TEMPLATES


@dataclass(frozen=True)
class PropertyResult:
    template: Template
    applies: bool | None  # None: the probe itself failed
    verdict: Verdict
    checker: str  # "foundry-invariant" | "halmos" | "-"
    poc: Poc | None = None
    notes: tuple[str, ...] = ()
    attack_source: str | None = None  # LLM attack search: the PoC test file (D-100)


@dataclass(frozen=True)
class ScanReport:
    fixture: str
    results: tuple[PropertyResult, ...]
    removed_tests: tuple[str, ...]
    excluded_from_symbolic: tuple[str, ...]
    seconds: float
    cost_usd: Decimal = Decimal(0)  # LLM spend of the scan (0 for templates only)
    workspace: Path | None = None  # the generated harnesses and the shipped PoC file (evidence) live here


# ---- helpers ---------------------------------------------------------------------------------------------------------


def _unknown(t: Template, reason: UnknownReason, detail: str, seconds: float = 0.0) -> Verdict:
    return Verdict(subject=t.id, outcome=Outcome.UNKNOWN, unknown_reason=reason, detail=detail[:2000],
                   seconds=Decimal(str(round(seconds, 3))))  # fmt: skip


def _forge_env(cfg: ScanConfig) -> dict[str, str]:
    return {
        "FOUNDRY_SOLC": cfg.solc,
        "FOUNDRY_INVARIANT_RUNS": str(cfg.invariant_runs),
        "FOUNDRY_INVARIANT_DEPTH": str(cfg.invariant_depth),
        "FOUNDRY_INVARIANT_FAIL_ON_REVERT": "false",
        "FOUNDRY_INVARIANT_SHRINK_RUN_LIMIT": "5000",
    }


def _raw_results(stdout: str) -> dict[str, dict[str, Any]]:
    """test name (without parentheses) -> raw forge result, across suites."""
    try:
        doc = json.loads(stdout)
    except json.JSONDecodeError as e:
        raise ForgeOutputError(f"forge output is not JSON: {stdout[:300]!r}") from e
    out: dict[str, dict[str, Any]] = {}
    for suite in doc.values():
        for name, res in suite.get("test_results", {}).items():
            out[name.split("(")[0]] = res
    return out


def _predicates(res: dict[str, dict[str, Any]]) -> dict[str, tuple[str, dict[str, Any] | None]]:
    """invariant name -> (status, failure). forge >= 1.10 runs every invariant of a contract in one campaign."""
    out: dict[str, tuple[str, dict[str, Any] | None]] = {}
    for r in res.values():
        fails = {f["name"]: f for f in r.get("invariant_failures") or []}
        for p in r.get("invariant_predicate_results") or []:
            out[p["name"]] = (p["status"], fails.get(p["name"]))
        for name, f in fails.items():
            out.setdefault(name, ("Failure", f))
    for name, r in res.items():
        if name.startswith("invariant_") and name not in out:
            out[name] = (r["status"], None)
    return out


def _steps_from_sequence(seq: Sequence[dict[str, Any]]) -> tuple[Step, ...]:
    steps = []
    for c in seq:
        data = str(c.get("calldata") or "0x")
        steps.append(
            Step(
                sender=_addr(c["sender"]),
                target=_addr(c["addr"]),
                calldata=f'hex"{data[2:]}"',
                warp=_int_or_none(c.get("warp")),
                roll=_int_or_none(c.get("roll")),
                note=f"{c.get('contract_name', '?')}.{c.get('signature') or c.get('func_name') or 'fallback'}"
                f"({c.get('args') or ''})",
            )
        )
    return tuple(steps)


def _int_or_none(v: Any) -> int | None:
    if v is None:
        return None
    return int(v, 0) if isinstance(v, str) else int(v)


def _addr(addr: str) -> str:
    """An address as a Solidity expression. A 64-digit literal avoids solc's checksum rule for 40-digit ones."""
    return f"address(uint160(uint256(0x{addr.lower().removeprefix('0x').rjust(64, '0')})))"


# ---- PoC replay ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Replayed:
    reproduced: bool  # failed with its own property's assertion
    detail: str
    passed: bool = False  # ran and passed: the property holds after the steps (used on patched code)


def replay_pocs(ws: Workspace, pocs: Sequence[Poc], cfg: ScanConfig) -> dict[str, Replayed]:
    """Write all PoCs into one contract and run each. Reproduced = failed with its property's assertion."""
    if not pocs:
        return {}
    (ws.root / POC_FILE).write_text(poc_contract(ws, pocs))
    try:
        run = forge_test(ws.root, match_contract="^QedraPoc$", image=cfg.image, timeout_s=cfg.forge_timeout_s,
                         extra_env={"FOUNDRY_SOLC": cfg.solc}, seed=cfg.seed)  # fmt: skip
        res = _raw_results(run.sandbox.stdout)
    except ForgeOutputError as e:
        return {p.test_name: Replayed(False, f"PoC run failed: {e}") for p in pocs}
    out = {}
    for p in pocs:
        r = res.get(p.test_name)
        if r is None:
            out[p.test_name] = Replayed(False, "PoC did not run")
            continue
        reason = str(r.get("reason") or "")
        ok = r["status"] == "Failure" and f"QEDRA:{p.template.id}" in reason
        out[p.test_name] = Replayed(ok, reason or r["status"], passed=r["status"] == "Success")
    return out


def _violated(t: Template, ws: Workspace, poc: Poc, cfg: ScanConfig, seconds: float) -> Verdict:
    cx = FoundryTestCounterexample(
        test_file=POC_FILE,
        test_name=poc.test_name,
        replay_command=("forge", "test", "--match-contract", "^QedraPoc$", "--match-test", f"^{poc.test_name}\\("),
        reproduced=True,
    )
    return Verdict(subject=t.id, outcome=Outcome.VIOLATED, evidence=cx, detail=f"found by {poc.found_by}; "
                   f"{len(poc.steps)} attacker transaction(s)", seconds=Decimal(str(round(seconds, 3))))  # fmt: skip


# ---- Halmos ----------------------------------------------------------------------------------------------------------


def halmos_scope(cfg: HalmosConfig, n: int, outcome_loop_hit: bool) -> Scope:
    """What a Halmos PASS of ``check_QEDRA_<t>_seq<n>`` explored (D-078)."""
    return Scope(
        max_call_depth=2,  # the attacker contract answers callbacks but never calls: nothing deeper is claimed
        max_loop_iterations=cfg.loop,
        max_sequence_length=n,
        fork_block_range=None,
        time_window=None,
        currency_set=frozenset(),
        solver=f"halmos+{SOLVER}",
        solver_version=HALMOS_VERSION,
        assumptions=(
            Assumption(name="dynamic_array_lengths", params={"max": cfg.max_array_length()}),
            Assumption(name="bytes_lengths", params={"max": max(cfg.default_bytes_lengths)}),
            Assumption(name="attacker_callbacks_make_no_calls"),
            Assumption(name="address_args_from_pool"),
            Assumption(name="attacker_eth", params={"max": str(ATTACKER_ETH)}),
            Assumption(name="attacker_token_capital", params={"source": "fixture_accounts"}),
            Assumption(name="block_time_unchanged"),
            Assumption(name="fixture_accounts_distinct_without_code"),
        ),
        notes=f"halmos {HALMOS_VERSION}; {n} symbolic attacker transaction(s); loop bound hit: {outcome_loop_hit}",
    )


def _halmos(
    ws: Workspace, plan: SymPlan, t: Template, cfg: ScanConfig, deadline: float
) -> tuple[str, Any, int, str, str]:
    """Run check_QEDRA_<t>_seq<n> for n in cfg.seq_lengths, stopping at the first non-PASS.

    Returns (status, payload, n, log, beyond) with status in pass | counterexample | unknown. When a longer
    sequence ends without an answer (timeout, tool error) after a shorter one passed, the result is the PASS at
    the longest length that passed (its Scope says so, D-087) and ``beyond`` says why longer ones are unchecked.
    """
    last: tuple[str, Any, int, str, str] = ("unknown", UnknownReason.TOOL_ERROR, 0, "halmos not run", "")

    def stop(reason: UnknownReason, n: int, why: str) -> tuple[str, Any, int, str, str]:
        if last[0] == "pass":
            return (*last[:4], f"{n} transaction(s) not checked: {why}")
        return ("unknown", reason, n, why, "")

    for n in cfg.seq_lengths:
        name = f"check_QEDRA_{t.id}_seq{n}"
        left = deadline - time.monotonic()
        if left < 30:
            return stop(UnknownReason.TIMEOUT, n, f"scan budget spent before {name}")
        try:
            run = halmos_test(ws.root, cfg.halmos, match_contract="QedraSymHarness", function=f"{name}\\(",
                              image=cfg.image, timeout_s=min(cfg.halmos_timeout_s, left), memory_mb=6144,
                              extra_env={"FOUNDRY_SOLC": cfg.solc})  # fmt: skip
        except HalmosOutputError as e:
            reason = UnknownReason.TIMEOUT if "timed out" in str(e) else UnknownReason.TOOL_ERROR
            return stop(reason, n, str(e)[:300])
        log = run.sandbox.stdout + run.sandbox.stderr
        try:
            o = run.by_name(name)
        except KeyError:
            return stop(UnknownReason.TOOL_ERROR, n, f"halmos did not report {name}: {_tool_message(log)[-800:]}")
        if o.exit is HalmosExit.PASS:
            last = ("pass", o, n, log, "")
            continue
        if o.exit is HalmosExit.COUNTEREXAMPLE and o.valid_models:
            return ("counterexample", o.valid_models[0], n, log, "")
        reason = UnknownReason.TIMEOUT if o.exit.name in {"TIMEOUT", "UNKNOWN"} else UnknownReason.TOOL_ERROR
        return stop(reason, n, f"halmos exit {o.exit.name} at {n} transaction(s)")
    return last


def _coverage_ok(ws: Workspace, cfg: ScanConfig) -> tuple[bool, str]:
    try:
        run = halmos_test(ws.root, cfg.halmos, match_contract="QedraSymHarness", function="check_QEDRA_coverage\\(",
                          image=cfg.image, timeout_s=cfg.halmos_timeout_s, memory_mb=6144,
                          extra_env={"FOUNDRY_SOLC": cfg.solc})  # fmt: skip
        o = run.by_name("check_QEDRA_coverage")
    except (HalmosOutputError, KeyError) as e:
        return False, f"halmos could not run the fixture: {e}"
    if o.exit is not HalmosExit.PASS:
        return False, f"halmos coverage check: {o.exit.name} (a tracked fixture contract is not a symbolic target)"
    return True, ""


# ---- the scan --------------------------------------------------------------------------------------------------------


def scan_fixture(  # noqa: PLR0912, PLR0915 - one pass over the pipeline, kept in one place for auditability
    project: Path, model: ContractModel, fixture: ContractDef, cfg: ScanConfig, *, budget_s: float = 3600.0
) -> ScanReport:
    start = time.monotonic()
    deadline = start + budget_s
    try:
        src = (project / fixture.source).read_bytes()
        fs = fixture_source_for_harness(fixture, src)
    except (IngestError, OSError) as e:
        rs = tuple(PropertyResult(t, None, _unknown(t, UnknownReason.UNSUPPORTED_FEATURE, str(e)), "-")
                   for t in cfg.templates)  # fmt: skip
        return ScanReport(fixture.name, rs, (), (), time.monotonic() - start)
    ws = prepare_workspace(project, Path(tempfile.mkdtemp(prefix="qedra-ws-")) / "p", fixture, fs, model.sources)
    harness = ws.root / "test/qedra/QedraHarness.t.sol"
    harness.write_text(fuzz_harness(ws, cfg.templates))

    # 1. fuzz (and applicability probes) ---------------------------------------------------------------------------
    try:
        run = forge_test(ws.root, match_contract="^QedraHarness$", image=cfg.image, timeout_s=cfg.forge_timeout_s,
                         extra_env=_forge_env(cfg), seed=cfg.seed, memory_mb=6144)  # fmt: skip
        res = _raw_results(run.sandbox.stdout)
    except ForgeOutputError as e:
        rs = tuple(PropertyResult(t, None, _unknown(t, UnknownReason.TOOL_ERROR, f"fuzz harness: {e}"), "-")
                   for t in cfg.templates)  # fmt: skip
        return ScanReport(fixture.name, rs, fs.removed_tests, (), time.monotonic() - start)
    preds = _predicates(res)
    fuzz_seconds = time.monotonic() - start

    applies: dict[str, bool | None] = {}
    for t in cfg.templates:
        r = res.get(f"test_QEDRA_applies_{t.id}")
        applies[t.id] = None if r is None or r["status"] == "Failure" else r["status"] == "Success"

    candidates: dict[str, Poc] = {}
    fuzz_note: dict[str, str] = {}
    for t in cfg.templates:
        if not applies[t.id]:
            continue
        status, failure = preds.get(f"invariant_QEDRA_{t.id}", ("missing", None))
        if status == "Failure" and failure is not None:
            seq = (failure.get("counterexample") or {}).get("Sequence")
            if isinstance(seq, list) and len(seq) == 2 and isinstance(seq[1], list):
                candidates[t.id] = Poc(t, _steps_from_sequence(seq[1]), "foundry invariant fuzzing")
            else:
                fuzz_note[t.id] = f"invariant failed without a call sequence: {failure.get('reason')}"
        elif status != "Success":
            fuzz_note[t.id] = f"invariant status {status}"

    # 2. reproduce fuzz candidates ------------------------------------------------------------------------------------
    replays = replay_pocs(ws, list(candidates.values()), cfg)
    results: dict[str, PropertyResult] = {}
    for tid, poc in candidates.items():
        t = poc.template
        rp = replays[poc.test_name]
        if rp.reproduced:
            results[tid] = PropertyResult(t, True, _violated(t, ws, poc, cfg, fuzz_seconds), "foundry-invariant",
                                          poc)  # fmt: skip
        else:
            fuzz_note[tid] = f"fuzz candidate did not reproduce: {rp.detail}"

    # 3. Halmos for the rest -------------------------------------------------------------------------------------------
    plan = sym_plan(ws, model, cfg.halmos.default_bytes_lengths)
    sym_templates = [t for t in cfg.templates if t.symbolic and applies[t.id] and t.id not in results]
    coverage_ok, coverage_detail = False, "no symbolic template applies"
    if sym_templates:
        (ws.root / "test/qedra/QedraSymHarness.t.sol").write_text(sym_harness(ws, plan, sym_templates,
                                                                                  cfg.seq_lengths))  # fmt: skip
        coverage_ok, coverage_detail = _coverage_ok(ws, cfg)
    halmos_pocs: dict[str, tuple[Poc, Any, int, str]] = {}
    for t in cfg.templates:
        if t.id in results:
            continue
        a = applies[t.id]
        note = fuzz_note.get(t.id, "")
        if a is None:
            results[t.id] = PropertyResult(t, None, _unknown(t, UnknownReason.TOOL_ERROR, "applicability probe failed"),
                                           "-")  # fmt: skip
            continue
        if not a:
            na = _unknown(t, UnknownReason.OUT_OF_SCOPE, "template does not apply to this fixture")
            results[t.id] = PropertyResult(t, False, na, "-")
            continue
        fuzzed = f"fuzzing ({cfg.invariant_runs} runs x {cfg.invariant_depth} calls) found no counterexample"
        if not t.symbolic:
            results[t.id] = PropertyResult(t, True, _unknown(t, UnknownReason.UNSUPPORTED_FEATURE,
                                           f"{fuzzed}; no symbolic check for this template. {note}"),
                                           "foundry-invariant")  # fmt: skip
            continue
        t0 = time.monotonic()
        status, payload, n, log, beyond = _halmos(ws, plan, t, cfg, deadline)
        took = time.monotonic() - t0
        if status == "counterexample":
            try:
                values = sym_values(payload.values)
                steps = poc_from_model(plan, values, n)
                reverts = values.get("cb_revert") == 1
                halmos_pocs[t.id] = (Poc(t, steps, f"halmos ({n} symbolic transactions)", reverts), payload, n, log)
            except ValueError as e:
                bad = _unknown(
                    t, UnknownReason.NOT_REPRODUCED, f"halmos counterexample could not be decoded: {e}", took
                )
                results[t.id] = PropertyResult(t, True, bad, "halmos")
            continue
        if status == "pass" and coverage_ok and not plan.excluded:
            scope = halmos_scope(cfg.halmos, n, payload.loop_bound_hit)
            cert = ProofCertificate(tool="halmos", tool_version=HALMOS_VERSION,
                                    command=("halmos", "--match-contract", "^QedraSymHarness$", "--function",
                                             f"^check_QEDRA_{t.id}_seq{n}$", *cfg.halmos.argv()),
                                    log_sha256=hashlib.sha256(log.encode()).hexdigest())  # fmt: skip
            v = Verdict(subject=t.id, outcome=Outcome.PROVEN, scope=scope, evidence=cert,
                        detail=f"{fuzzed}; halmos PASS over {n} symbolic attacker transaction(s)"
                        + (f"; {beyond}" if beyond else ""),
                        seconds=Decimal(str(round(took, 3))))  # fmt: skip
            results[t.id] = PropertyResult(t, True, v, "halmos")
            continue
        if status == "pass":
            why = coverage_detail if not coverage_ok else f"functions not modelled: {'; '.join(plan.excluded)[:600]}"
            results[t.id] = PropertyResult(t, True, _unknown(t, UnknownReason.UNSUPPORTED_FEATURE,
                                           f"{fuzzed}; halmos passed but the proof would be incomplete: {why}", took),
                                           "halmos")  # fmt: skip
            continue
        results[t.id] = PropertyResult(t, True, _unknown(t, payload, f"{fuzzed}; {log[-600:]}", took), "halmos")

    # 4. reproduce Halmos candidates --------------------------------------------------------------------------------
    if halmos_pocs:
        replays = replay_pocs(ws, [p for p, *_ in halmos_pocs.values()], cfg)
        for tid, (poc, _, _, _) in halmos_pocs.items():
            t = poc.template
            rp = replays[poc.test_name]
            if rp.reproduced:
                results[tid] = PropertyResult(t, True, _violated(t, ws, poc, cfg, 0.0), "halmos", poc)
            else:
                bad = _unknown(t, UnknownReason.NOT_REPRODUCED, f"halmos counterexample did not replay: {rp.detail}")
                results[tid] = PropertyResult(t, True, bad, "halmos")
    # 5. the final PoC file holds every reproduced PoC; run it once more so the evidence is the file as shipped
    shipped = [r.poc for r in results.values() if r.poc is not None]
    if shipped:
        final = replay_pocs(ws, shipped, cfg)
        for p in shipped:
            if not final[p.test_name].reproduced:
                t = p.template
                results[t.id] = PropertyResult(t, True, _unknown(t, UnknownReason.NOT_REPRODUCED,
                                               f"PoC stopped reproducing in the combined file: "
                                               f"{final[p.test_name].detail}"), results[t.id].checker)  # fmt: skip
    ordered = tuple(results[t.id] for t in cfg.templates)
    return ScanReport(fixture.name, ordered, fs.removed_tests, plan.excluded, time.monotonic() - start,
                      workspace=ws.root)  # fmt: skip
