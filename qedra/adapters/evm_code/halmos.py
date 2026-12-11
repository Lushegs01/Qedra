"""Run Halmos (bounded symbolic testing) in the sandbox and derive an honest ``Scope`` from the flags actually used.

Facts established in the M1 spike (spikes/toolchain-halmos.md, docs/TOOLCHAIN_LIMITS.md H-1..H-10):

* **H-1** Halmos reports PASS with exit code 0 when only *some* paths hit the loop-unrolling bound; the cut-off paths
  are silently dropped. The only machine-readable signal is ``num_bounded_loops > 0``. A PASS is therefore never
  read as more than "no violation on the paths explored within --loop and the array lengths used".
* **H-2** Dynamic arrays are explored only at the configured lengths (default 0,1,2). Raising ``--loop`` alone does
  not explore longer arrays. :func:`halmos_scope` records the lengths as a structured assumption.
* **H-3** Foundry >= 1.x compiles ``new X()`` in tests into a ``deployCode`` cheatcode (dynamic test linking) that
  Halmos 0.3.3 does not support. We force ``FOUNDRY_DYNAMIC_TEST_LINKING=false`` regardless of the project config.
* **H-4** A project ``halmos.toml`` would silently change bounds. We always pass ``--config`` pointing at an empty,
  QEDRA-owned file and pass every scope-relevant flag explicitly.

The Halmos-to-verdict mapping (PASS -> PROVEN within scope, counterexample -> VIOLATED only after a Foundry replay)
lives in the M5 checker layer. This module only runs, parses and states scope.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import Any

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE, FOUNDRY_SANDBOX_ENV
from qedra.core.models.scope import Assumption, Scope
from qedra.sandbox.docker import SandboxResult, SandboxSpec, run, stage_source

HALMOS_VERSION = "0.3.3"
HALMOS_BIN = "/opt/halmos/bin/halmos"
EMPTY_CONFIG = "/opt/qedra-halmos/halmos.toml"
SOLVER = "yices"

HALMOS_SANDBOX_ENV: dict[str, str] = {
    **FOUNDRY_SANDBOX_ENV,
    "FOUNDRY_DYNAMIC_TEST_LINKING": "false",  # H-3
}


class HalmosExit(IntEnum):
    """Per-test exit codes of halmos 0.3.3 (``halmos.__main__.Exitcode``)."""

    PASS = 0
    COUNTEREXAMPLE = 1
    TIMEOUT = 2
    STUCK = 3  # e.g. symbolic CALLDATACOPY size; nothing was explored to completion
    REVERT_ALL = 4
    EXCEPTION = 5  # halmos crashed on this test (e.g. RecursionError on a symbolic delegatecall target)


@dataclass(frozen=True)
class HalmosConfig:
    loop: int = 2
    default_array_lengths: tuple[int, ...] = (0, 1, 2)
    array_lengths: dict[str, tuple[int, ...]] = field(default_factory=dict)
    default_bytes_lengths: tuple[int, ...] = (0, 65, 1024)
    solver_timeout_assertion_s: int = 60

    def __post_init__(self) -> None:
        if self.loop < 1 or self.solver_timeout_assertion_s < 1:
            raise ValueError("loop and assertion timeout must be >= 1")
        lengths = [self.default_array_lengths, self.default_bytes_lengths, *self.array_lengths.values()]
        if any(not ls or min(ls) < 0 for ls in lengths):
            raise ValueError("array lengths must be non-empty and non-negative")

    def argv(self) -> list[str]:
        args = [
            "--config",
            EMPTY_CONFIG,  # H-4
            "--loop",
            str(self.loop),
            "--default-array-lengths",
            ",".join(map(str, self.default_array_lengths)),
            "--default-bytes-lengths",
            ",".join(map(str, self.default_bytes_lengths)),
            "--solver",
            SOLVER,
            "--solver-timeout-assertion",
            f"{self.solver_timeout_assertion_s}s",
            "--storage-layout",
            "solidity",
            "--width",
            "0",  # 0 = unlimited paths; never prune silently
            "--depth",
            "0",  # 0 = unlimited path length
            "--forge-build-out",
            FOUNDRY_SANDBOX_ENV["FOUNDRY_OUT"],
        ]
        if self.array_lengths:
            spec = ",".join(
                f"{k}={{{','.join(map(str, v))}}}" if len(v) > 1 else f"{k}={v[0]}"
                for k, v in sorted(self.array_lengths.items())
            )
            args += ["--array-lengths", spec]
        return args

    def max_array_length(self) -> int:
        return max(max(v) for v in [self.default_array_lengths, *self.array_lengths.values()])


@dataclass(frozen=True)
class HalmosModel:
    is_valid: bool
    values: dict[str, int]  # variable_name -> value


@dataclass(frozen=True)
class HalmosOutcome:
    contract: str
    name: str
    exit: HalmosExit
    num_bounded_loops: int | None
    models: tuple[HalmosModel, ...]

    @property
    def loop_bound_hit(self) -> bool:
        return bool(self.num_bounded_loops)

    @property
    def valid_models(self) -> tuple[HalmosModel, ...]:
        return tuple(m for m in self.models if m.is_valid)


@dataclass(frozen=True)
class HalmosRun:
    outcomes: tuple[HalmosOutcome, ...]
    config: HalmosConfig
    sandbox: SandboxResult

    def by_name(self, prefix: str) -> HalmosOutcome:
        hits = [o for o in self.outcomes if o.name.split("(")[0] == prefix]
        if len(hits) != 1:
            raise KeyError(f"{len(hits)} halmos tests named {prefix!r}")
        return hits[0]


class HalmosOutputError(RuntimeError):
    """No parseable halmos JSON. Callers map this to UNKNOWN(tool_error)."""


def _model(raw: Any) -> HalmosModel:
    vals: dict[str, int] = {}
    for v in (raw.get("model") or {}).values():
        val = v.get("value")
        if isinstance(val, int) and not isinstance(val, bool):
            # full_name is unique; halmos 0.3.3's variable_name is only the text before the first "_" of the
            # symbol's name (e.g. "s1" for s1_fn, s1_sender, ...), so keying by it silently merged values (H-14)
            vals[str(v.get("full_name") or v.get("variable_name"))] = val
    return HalmosModel(is_valid=bool(raw.get("is_valid")), values=vals)


def parse_halmos_json(text: str) -> tuple[HalmosOutcome, ...]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise HalmosOutputError(f"halmos output is not JSON: {text[:200]!r}") from e
    results = data.get("test_results") if isinstance(data, dict) else None
    if not isinstance(results, dict):
        raise HalmosOutputError("halmos JSON has no test_results")
    out: list[HalmosOutcome] = []
    for contract, tests in sorted(results.items()):
        for t in tests:
            try:
                code = HalmosExit(t["exitcode"])
            except (KeyError, ValueError) as e:
                raise HalmosOutputError(f"unknown halmos exitcode in {contract}: {t.get('exitcode')!r}") from e
            out.append(
                HalmosOutcome(
                    contract=contract,
                    name=t["name"],
                    exit=code,
                    num_bounded_loops=t.get("num_bounded_loops"),
                    models=tuple(_model(m) for m in (t.get("models") or [])),
                )
            )
    return tuple(out)


def halmos_scope(config: HalmosConfig, outcome: HalmosOutcome) -> Scope:
    """The scope a Halmos PASS actually supports. Never claims more than the flags used.

    * ``max_loop_iterations`` is the ``--loop`` bound, whether or not it was hit (H-1).
    * Dynamic-array exploration is recorded as ``dynamic_array_lengths(max=..)`` (H-2); :meth:`Scope.covers` puts a
      bug that needs a longer array outside this scope.
    * ``max_call_depth`` is "unbounded" (halmos runs with ``--depth 0``; the EVM's own 1024 limit applies).
    * ``max_sequence_length`` is "not_applicable" for ``check_*`` tests: the property covers the scenario written
      in the test. Per D-013 a bug needing a longer sequence then counts as INSIDE scope (conservative).
    """
    if outcome.exit is not HalmosExit.PASS:
        raise ValueError("only a PASS has a scope; other outcomes are counterexamples or UNKNOWN")
    assumptions = [
        Assumption(name="dynamic_array_lengths", params={"max": config.max_array_length()}),
        Assumption(name="bytes_lengths", params={"max": max(config.default_bytes_lengths)}),
    ]
    notes = f"halmos {HALMOS_VERSION}, solver {SOLVER}; loop bound hit: {outcome.loop_bound_hit}"
    return Scope(
        max_call_depth="unbounded",
        max_loop_iterations=config.loop,
        max_sequence_length="not_applicable",
        fork_block_range=None,
        time_window=None,
        currency_set=frozenset(),
        solver=f"halmos+{SOLVER}",
        solver_version=HALMOS_VERSION,
        assumptions=tuple(assumptions),
        notes=notes,
    )


_LINT = re.compile(r"^(?:warning|note|help)\[[\w-]+\]:.*?(?=^\S|\Z)", re.MULTILINE | re.DOTALL)


def _tool_message(text: str) -> str:
    """The tail of Halmos's output without forge's lint notes, which otherwise hide the real error (M5 known issue)."""
    lines = [
        ln for ln in _LINT.sub("", text).splitlines() if ln.strip() and not ln.lstrip().startswith(("│", "╭", "|", "="))
    ]
    return "\n".join(lines)[-1500:]


def halmos_test(
    project: Path,
    config: HalmosConfig,
    *,
    match_contract: str | None = None,
    function: str | None = None,
    image: str = ANALYSER_IMAGE,
    timeout_s: float = 900.0,
    memory_mb: int = 4096,
    extra_env: Mapping[str, str] | None = None,
) -> HalmosRun:
    """Stage ``project`` and run halmos in the sandbox (no network, read-only source)."""
    outdir = Path(tempfile.mkdtemp(prefix="qedra-halmos-"))
    os.chmod(outdir, 0o777)  # noqa: S103 - the sandbox user (65534) writes the JSON report here; dir is private tmp
    cmd = [*config.argv(), "--root", "/src", "--json-output", "/out/halmos.json"]
    if match_contract:
        cmd += ["--match-contract", match_contract]
    if function:
        cmd += ["--function", function]
    res = run(
        SandboxSpec(
            image=image,
            entrypoint=HALMOS_BIN,
            command=tuple(cmd),
            source_dir=stage_source(project),
            output_dir=outdir,
            env={**HALMOS_SANDBOX_ENV, **(extra_env or {})},
            memory_mb=memory_mb,
            tmpfs_mb=1024,
            timeout_s=timeout_s,
        )
    )
    report = outdir / "halmos.json"
    try:
        return _halmos_result(res, report, config, timeout_s)
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def _halmos_result(res: SandboxResult, report: Path, config: HalmosConfig, timeout_s: float) -> HalmosRun:
    if res.timed_out:
        raise HalmosOutputError(f"halmos timed out after {timeout_s}s")
    if not report.exists():
        raise HalmosOutputError(
            f"halmos wrote no report (exit {res.exit_code}): {_tool_message(res.stdout + chr(10) + res.stderr)}"
        )
    return HalmosRun(outcomes=parse_halmos_json(report.read_text()), config=config, sandbox=res)
