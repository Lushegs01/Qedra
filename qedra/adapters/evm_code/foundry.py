"""Run Foundry (forge) inside the analysis sandbox and parse its results into typed outcomes.

Facts established in the M1 spike (spikes/toolchain-foundry.md, docs/TOOLCHAIN_LIMITS.md):

* The analysed source is mounted read-only, so every path forge writes is redirected into the container's tmpfs via
  ``FOUNDRY_*`` environment variables. ``--cache-path`` alone is NOT enough: fuzz/invariant failure persistence
  directories default to ``cache/...`` relative to the project and must be redirected separately.
* Because the failure-persistence directory is fresh in every sandbox run, forge never replays earlier failing
  inputs. Determinism therefore comes only from a fixed fuzz seed; :func:`forge_test` always passes one.
* A forge fuzz/invariant PASS is never a proof. This module reports raw outcomes; mapping them to verdicts (a FAIL
  can become VIOLATED once reproduced; a PASS is at most evidence for a *bounded* claim) happens in the checker
  layer (M5).
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from qedra.sandbox.docker import SandboxResult, SandboxSpec, run, stage_source

ANALYSER_IMAGE = os.environ.get("QEDRA_ANALYSER_IMAGE", "qedra-analyser:dev")
DEFAULT_SEED = "0x51ed"

FOUNDRY_SANDBOX_ENV: dict[str, str] = {
    "FOUNDRY_OUT": "/tmp/out",  # noqa: S108 - container tmpfs
    "FOUNDRY_CACHE_PATH": "/tmp/cache",  # noqa: S108
    "FOUNDRY_FUZZ_FAILURE_PERSIST_DIR": "/tmp/cache/fuzz",  # noqa: S108
    "FOUNDRY_INVARIANT_FAILURE_PERSIST_DIR": "/tmp/cache/invariant",  # noqa: S108
    "FOUNDRY_OFFLINE": "true",
    "FOUNDRY_DISABLE_NIGHTLY_WARNING": "1",
}


# F-10: under a CPU quota below 2, forge 1.10.1 deadlocks (0% CPU, threads parked on
# futex/epoll) in tests that use file cheatcodes such as vm.readFile. Every forge run
# gets at least this many CPUs; the sandbox timeout still bounds any other hang.
FORGE_MIN_CPUS = 2.0


class ForgeStatus(StrEnum):
    SUCCESS = "Success"
    FAILURE = "Failure"
    SKIPPED = "Skipped"


class ForgeKind(StrEnum):
    UNIT = "unit"
    FUZZ = "fuzz"
    INVARIANT = "invariant"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ForgeTestOutcome:
    suite: str  # "test/S4.t.sol:S4Test"
    name: str  # "testFuzz_distribute_conserves(uint8,uint96)"
    status: ForgeStatus
    kind: ForgeKind
    reason: str | None
    counterexample: dict[str, Any] | None  # raw forge counterexample (single call or call sequence)
    runs: int | None  # fuzz runs / invariant runs actually executed


@dataclass(frozen=True)
class ForgeRun:
    outcomes: tuple[ForgeTestOutcome, ...]
    sandbox: SandboxResult

    def by_name(self, name_prefix: str) -> ForgeTestOutcome:
        hits = [o for o in self.outcomes if o.name.split("(")[0] == name_prefix]
        if len(hits) != 1:
            raise KeyError(f"{len(hits)} tests named {name_prefix!r}")
        return hits[0]


class ForgeOutputError(RuntimeError):
    """forge produced no parseable JSON (compile error, crash, timeout). Callers map this to UNKNOWN(tool_error)."""

    stderr: str = ""  # full compiler/forge output when available


def _kind(raw: Any) -> tuple[ForgeKind, int | None]:
    if isinstance(raw, dict):
        if "Fuzz" in raw:
            return ForgeKind.FUZZ, raw["Fuzz"].get("runs")
        if "Invariant" in raw:
            return ForgeKind.INVARIANT, raw["Invariant"].get("runs")
        if "Unit" in raw:
            return ForgeKind.UNIT, None
    return ForgeKind.UNKNOWN, None


def parse_forge_json(stdout: str) -> tuple[ForgeTestOutcome, ...]:
    """Parse ``forge test --json`` output. Raises :class:`ForgeOutputError` rather than guessing."""
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as e:
        raise ForgeOutputError(f"forge output is not JSON: {stdout[:200]!r}") from e
    if not isinstance(data, dict):
        raise ForgeOutputError("forge JSON root is not an object")
    out: list[ForgeTestOutcome] = []
    for suite, body in sorted(data.items()):
        for name, res in sorted(body.get("test_results", {}).items()):
            try:
                status = ForgeStatus(res["status"])
            except (KeyError, ValueError) as e:
                raise ForgeOutputError(f"unknown status for {suite}::{name}: {res.get('status')!r}") from e
            kind, runs = _kind(res.get("kind"))
            reason = res.get("reason") or None
            cx = res.get("counterexample")
            # forge >= 1.x reports invariant failures in a separate list and leaves the top-level fields null
            # (M1 finding F-6). Take the anchor failure and normalise {"Sequence": [count, [calls]]}.
            inv = res.get("invariant_failures") or []
            if status is ForgeStatus.FAILURE and inv:
                anchor = next((f for f in inv if f.get("is_anchor")), inv[0])
                reason = reason or anchor.get("reason")
                cx = cx or anchor.get("counterexample")
            if isinstance(cx, dict) and "Sequence" in cx:
                seq = cx["Sequence"]
                if isinstance(seq, list) and len(seq) == 2 and isinstance(seq[0], int) and isinstance(seq[1], list):
                    cx = {"Sequence": seq[1]}
            out.append(
                ForgeTestOutcome(
                    suite=suite,
                    name=name,
                    status=status,
                    kind=kind,
                    reason=reason,
                    counterexample=cx,
                    runs=runs,
                )
            )
    return tuple(out)


def forge_test(
    project: Path,
    *,
    match_path: str | None = None,
    match_test: str | None = None,
    seed: str = DEFAULT_SEED,
    image: str = ANALYSER_IMAGE,
    timeout_s: float = 600.0,
    memory_mb: int = 4096,
    extra_env: Mapping[str, str] | None = None,
    match_contract: str | None = None,
    with_logs: bool = False,
) -> ForgeRun:
    """Stage ``project`` and run ``forge test --json`` in the sandbox (no network, read-only source).

    ``with_logs``: add ``-vv`` so the JSON carries ``decoded_logs`` (forge leaves them out otherwise, F-12).
    """
    cmd = ["test", "--json", "--fuzz-seed", seed]
    if with_logs:
        cmd.append("-vv")
    if match_path:
        cmd += ["--match-path", match_path]
    if match_test:
        cmd += ["--match-test", match_test]
    if match_contract:
        cmd += ["--match-contract", match_contract]
    res = run(
        SandboxSpec(
            image=image,
            entrypoint="forge",
            command=tuple(cmd),
            source_dir=stage_source(project),
            env={**FOUNDRY_SANDBOX_ENV, **(extra_env or {})},
            memory_mb=memory_mb,
            cpus=FORGE_MIN_CPUS,
            tmpfs_mb=2048,
            timeout_s=timeout_s,
        )
    )
    if res.timed_out:
        raise ForgeOutputError(f"forge timed out after {timeout_s}s")
    try:
        outcomes = parse_forge_json(res.stdout)
    except ForgeOutputError as e:
        err = ForgeOutputError(f"{e} (exit {res.exit_code}; stderr: {res.stderr.strip()[-1500:]!r})")
        err.stderr = res.stderr + "\n" + res.stdout  # compiler diagnostics, for callers that attribute them
        raise err from e
    return ForgeRun(outcomes=outcomes, sandbox=res)
