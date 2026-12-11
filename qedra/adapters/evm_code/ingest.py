"""Ingest a Foundry project (spec 6.1): compile it in the sandbox and build a typed :class:`ContractModel`.

The model comes from the compiler's own output (ABI and AST, read from the artifacts ``forge build --ast`` writes to
the sandbox's output directory), so it is exact for what the compiler accepted. Slither facts (modifiers, state
reads and writes, external calls) can be attached with :func:`with_slither_facts`; Slither's IR gaps (S-1..S-3) are
carried in each function's ``facts_complete`` flag.

A *fixture* is a test contract with a ``setUp()``: the project's own deployment of the system. Verify's harnesses
inherit a fixture (D-075) after :func:`fixture_source_for_harness` has removed its test functions, so no test the
project wrote (for a benchmark case: the known exploit) is compiled into, or run by, the analysis.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qedra.adapters.evm_code.foundry import ANALYSER_IMAGE, FORGE_MIN_CPUS, FOUNDRY_SANDBOX_ENV
from qedra.adapters.evm_code.slither import ContractFacts
from qedra.sandbox.docker import SandboxSpec, run, stage_source

TEST_FUNCTION = re.compile(r"^(test|invariant|check|prove|statefulFuzz)")  # Foundry, Halmos, Kontrol prefixes


class IngestError(RuntimeError):
    """The project could not be compiled or understood; every property becomes UNKNOWN."""


@dataclass(frozen=True)
class AbiFunction:
    name: str
    signature: str
    selector: str
    mutability: str  # pure | view | nonpayable | payable

    @property
    def mutates(self) -> bool:
        return self.mutability in {"nonpayable", "payable"}


@dataclass(frozen=True)
class StateVar:
    name: str
    type_string: str  # compiler type string, e.g. "contract Stablecoin", "address", "uint256"
    visibility: str
    constant: bool

    @property
    def holds_account(self) -> bool:
        """An account the harness can read: contract- or address-typed and visible to a derived contract."""
        t = self.type_string
        typed = t.startswith("contract ") or t in {"address", "address payable"}
        return typed and self.visibility != "private"


@dataclass(frozen=True)
class Span:
    start: int  # byte offsets into the UTF-8 source
    length: int

    @classmethod
    def parse(cls, src: str) -> Span:
        start, length, _ = (int(x) for x in src.split(":"))
        return cls(start, length)


@dataclass(frozen=True)
class FunctionDef:
    name: str
    kind: str  # function | constructor | fallback | receive
    visibility: str
    virtual: bool
    span: Span
    header_end: int  # byte offset where the body (or ';') starts


@dataclass(frozen=True)
class ContractDef:
    name: str
    source: str  # project-relative path
    kind: str  # contract | interface | library
    abstract: bool
    bases: tuple[str, ...]  # linearised, most derived first
    abi: tuple[AbiFunction, ...]
    state_vars: tuple[StateVar, ...]
    functions: tuple[FunctionDef, ...]
    facts: ContractFacts | None = None
    # Top-level members in source order: (AST node type, name, span). Used to show a model the fixture's
    # declarations and setUp without its other functions and modifiers (D-097).
    members: tuple[tuple[str, str, Span], ...] = ()

    def fn(self, name: str) -> FunctionDef | None:
        return next((f for f in self.functions if f.name == name and f.kind == "function"), None)

    @property
    def is_test(self) -> bool:
        return "Test" in self.bases[1:] or "DSTest" in self.bases[1:]


@dataclass(frozen=True)
class ContractModel:
    contracts: Mapping[tuple[str, str], ContractDef]  # (source, name)
    solc: str
    warnings: tuple[str, ...] = ()
    sources: frozenset[str] = frozenset()  # project-relative sources the build compiled (workspace pruning, D-091)

    def named(self, name: str, source: str | None = None) -> ContractDef:
        hits = [c for (s, n), c in self.contracts.items() if n == name and (source is None or s == source)]
        if len(hits) != 1:
            raise IngestError(f"{len(hits)} contracts named {name!r}" + (f" in {source}" if source else ""))
        return hits[0]

    def fixtures(self) -> list[ContractDef]:
        """Test contracts (under the project's test tree) that define setUp()."""
        return [c for c in self.contracts.values() if c.is_test and c.kind == "contract" and c.fn("setUp")]

    def system_contracts(self) -> list[ContractDef]:
        return [c for c in self.contracts.values() if not c.is_test and c.kind == "contract" and not c.abstract]


# ---- compile ---------------------------------------------------------------------------------------------------------


def _outdir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="qedra-build-"))
    os.chmod(d, 0o777)  # noqa: S103 - the sandbox user writes the artefacts; the directory is private tmp
    return d


def compile_project(
    project: Path, *, solc: str, image: str = ANALYSER_IMAGE, timeout_s: float = 900.0, paths: Sequence[str] = ()
) -> tuple[Path, str]:
    """``forge build --ast [paths]`` in the sandbox. Returns the artefact directory and the compiler's stderr.

    ``paths`` limits the build to those files and their imports (F-10: a whole-project ``--ast`` build can fail
    on code the fixture never uses).
    """
    out = _outdir()
    res = run(
        SandboxSpec(
            image=image,
            entrypoint="forge",
            command=("build", "--ast", *paths),
            source_dir=stage_source(project),
            output_dir=out,
            # F-11: dynamic test linking rewrites test sources before compiling, so AST offsets would not match
            # the file on disk; off, whatever the project config says (as for Halmos, H-3)
            env={
                **FOUNDRY_SANDBOX_ENV,
                "FOUNDRY_OUT": "/out/artifacts",
                "FOUNDRY_SOLC": solc,
                "FOUNDRY_DYNAMIC_TEST_LINKING": "false",
            },
            memory_mb=6144,
            cpus=FORGE_MIN_CPUS,
            tmpfs_mb=2048,
            timeout_s=timeout_s,
        )
    )
    if res.timed_out or res.exit_code != 0:
        shutil.rmtree(out, ignore_errors=True)
    if res.timed_out:
        raise IngestError(f"forge build timed out after {timeout_s}s")
    if res.exit_code != 0:
        raise IngestError(f"forge build failed (exit {res.exit_code}): {(res.stderr or res.stdout)[-800:]}")
    return out / "artifacts", res.stderr


def _abi(raw: list[Any], identifiers: Mapping[str, str]) -> tuple[AbiFunction, ...]:
    out = []
    for item in raw:
        if item.get("type") != "function":
            continue
        sig = f"{item['name']}({','.join(_abi_type(i) for i in item.get('inputs', []))})"
        sel = identifiers.get(sig)
        if sel is None:
            raise IngestError(f"no selector for {sig}")
        out.append(AbiFunction(item["name"], sig, sel, item.get("stateMutability", "nonpayable")))
    return tuple(sorted(out, key=lambda f: f.signature))


def _abi_type(i: Mapping[str, Any]) -> str:
    t = str(i["type"])
    if t.startswith("tuple"):
        return f"({','.join(_abi_type(c) for c in i.get('components', []))}){t[5:]}"
    return t


def _walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _functions(cnode: Mapping[str, Any]) -> tuple[FunctionDef, ...]:
    out = []
    for n in cnode.get("nodes", []):
        if n.get("nodeType") != "FunctionDefinition":
            continue
        span = Span.parse(n["src"])
        body = n.get("body")
        header_end = Span.parse(body["src"]).start if body else span.start + span.length
        out.append(FunctionDef(n.get("name", ""), n.get("kind", "function"), n.get("visibility", ""),
                               bool(n.get("virtual")), span, header_end))  # fmt: skip
    return tuple(out)


def _members(cnode: Mapping[str, Any]) -> tuple[tuple[str, str, Span], ...]:
    return tuple(
        (str(n.get("nodeType")), str(n.get("name", "")), Span.parse(n["src"]))
        for n in cnode.get("nodes", [])
        if "src" in n
    )


def _state_vars(cnode: Mapping[str, Any]) -> tuple[StateVar, ...]:
    return tuple(
        StateVar(
            n["name"],
            n.get("typeDescriptions", {}).get("typeString", ""),
            n.get("visibility", "internal"),
            bool(n.get("constant")),
        )
        for n in cnode.get("nodes", [])
        if n.get("nodeType") == "VariableDeclaration" and n.get("stateVariable")
    )


def load_model(artifacts: Path, solc: str, warnings: str = "") -> ContractModel:
    """Build the model from forge artefacts. Each (source, contract) appears once, with its own AST node."""
    by_id: dict[int, str] = {}
    pending: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    seen_sources: set[str] = set()
    for path in sorted(artifacts.rglob("*.json")):
        if path.parent.name == "build-info" or path.name.startswith("VmContractHelper"):
            continue
        try:
            art = json.loads(path.read_text())
        except json.JSONDecodeError as e:
            raise IngestError(f"unreadable artefact {path.name}: {e}") from e
        ast = art.get("ast")
        if not isinstance(ast, dict):
            continue
        source = str(ast.get("absolutePath", ""))
        for n in _walk(ast):
            if n.get("nodeType") == "ContractDefinition":
                by_id[int(n["id"])] = n["name"]
        cname = path.stem
        cnode = next((n for n in ast.get("nodes", []) if n.get("nodeType") == "ContractDefinition"
                      and n.get("name") == cname), None)  # fmt: skip
        if cnode is None:
            continue
        seen_sources.add(source)
        pending.append((art, cnode, source))
    contracts: dict[tuple[str, str], ContractDef] = {}
    compiled = _compiled_sources(artifacts)
    for art, cnode, source in pending:
        key = (source, cnode["name"])
        if key in contracts:
            continue
        bases = tuple(by_id.get(int(i), f"#{i}") for i in cnode.get("linearizedBaseContracts", []))
        contracts[key] = ContractDef(
            name=cnode["name"],
            source=source,
            kind=cnode.get("contractKind", "contract"),
            abstract=bool(cnode.get("abstract")),
            bases=bases,
            abi=_abi(art.get("abi", []), art.get("methodIdentifiers", {})),
            state_vars=_state_vars(cnode),
            functions=_functions(cnode),
            members=_members(cnode),
        )
    if not contracts:
        raise IngestError("the build produced no contract artefacts")
    return ContractModel(contracts, solc, tuple(w for w in warnings.splitlines() if w.startswith("Warning")), compiled)


def _compiled_sources(artifacts: Path) -> frozenset[str]:
    """Project-relative paths of every source the build compiled (from forge's build-info)."""
    out: set[str] = set()
    for bi in (artifacts / "build-info").glob("*.json"):
        try:
            doc = json.loads(bi.read_text())
        except json.JSONDecodeError as e:
            raise IngestError(f"unreadable build-info {bi.name}: {e}") from e
        if doc.get("source_edits"):  # F-11: AST offsets would point into edited text, not the file on disk
            raise IngestError("forge edited sources before compiling (dynamic test linking); AST offsets unusable")
        paths = doc.get("source_id_to_path", {}).values()
        for raw in paths:
            rel = str(raw).removeprefix("/src/")
            if not rel.startswith("/"):
                out.add(rel)
    if not out:
        raise IngestError("the build recorded no project sources (build-info missing)")
    return frozenset(out)


def ingest(project: Path, *, solc: str, image: str = ANALYSER_IMAGE, paths: Sequence[str] = ()) -> ContractModel:
    """Compile (optionally only ``paths`` and their imports) and build the model."""
    if not (project / "foundry.toml").exists():
        raise IngestError("not a Foundry project (no foundry.toml); other frameworks are unsupported in v1")
    artifacts, stderr = compile_project(project, solc=solc, image=image, paths=paths)
    try:
        return load_model(artifacts, solc, stderr)
    finally:
        shutil.rmtree(artifacts.parent if artifacts.name == "artifacts" else artifacts, ignore_errors=True)


def with_slither_facts(model: ContractModel, facts: Mapping[str, ContractFacts]) -> ContractModel:
    out = {k: _with_facts(c, facts.get(c.name)) for k, c in model.contracts.items()}
    return ContractModel(out, model.solc, model.warnings, model.sources)


def _with_facts(c: ContractDef, f: ContractFacts | None) -> ContractDef:
    if f is None or f.file != c.source:
        return c
    return ContractDef(c.name, c.source, c.kind, c.abstract, c.bases, c.abi, c.state_vars, c.functions, f, c.members)


# ---- fixtures --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FixtureSource:
    """The fixture's source file prepared for a harness, and what was removed from it."""

    text: str
    removed_tests: tuple[str, ...]
    accounts: tuple[str, ...]  # state variables the harness may read as accounts
    skipped_accounts: tuple[str, ...] = field(default=())  # private account variables (invisible to the harness)


def fixture_source_for_harness(
    fixture: ContractDef, source_text: bytes, *, keep: Collection[str] = ()
) -> FixtureSource:
    """Remove every test function (except those named in ``keep``) and make ``setUp`` overridable.

    Offsets come from the compiler's AST (bytes, not characters). Edits are applied back to front. ``keep`` is
    used only by the benchmark's post-exploit check, which runs the case's own exploit test inside a harness.
    """
    setup = fixture.fn("setUp")
    if setup is None:
        raise IngestError(f"{fixture.name} has no setUp()")
    edits: list[tuple[int, int, bytes]] = []
    removed = []
    for f in fixture.functions:
        if f.name in keep:
            continue
        if f.kind == "function" and TEST_FUNCTION.match(f.name) and f.visibility in {"public", "external"}:
            edits.append((f.span.start, f.span.start + f.span.length, b""))
            removed.append(f.name)
    if not setup.virtual:
        header = source_text[setup.span.start : setup.header_end]
        m = re.search(rb"\b(public|external)\b", header)
        if m is None:
            raise IngestError("setUp() is not public")
        at = setup.span.start + m.end()
        edits.append((at, at, b" virtual"))
    text = source_text
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:start] + repl + text[end:]
    accounts = tuple(v.name for v in fixture.state_vars if v.holds_account)
    skipped = tuple(
        v.name
        for v in fixture.state_vars
        if v.visibility == "private" and (v.type_string.startswith("contract ") or v.type_string.startswith("address"))
    )
    return FixtureSource(text.decode(), tuple(removed), accounts, skipped)
