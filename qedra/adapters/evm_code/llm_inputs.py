"""What Verify shows a language model about a project (spec 6.2, 6.5).

Three pieces: the project's own sources (dependencies under ``lib/`` are named, not shown), a *fixture view* (the
fixture's declarations and ``setUp`` plus the internal functions ``setUp`` calls, without its tests, other functions
or modifiers, D-097), and the harness API the model may use.

The benchmark sends everything with comments removed (``strip_comments=True`` for every case, D-098): authored cases
carry a "QEDRA benchmark" header and patched lines carry "QEDRA patch" notes, and comments are the obvious channel for
ground truth to leak. Product scans keep comments, which carry the developer's intent.
"""

from __future__ import annotations

import re
from pathlib import Path

from qedra.adapters.evm_code.ingest import ContractDef, ContractModel

MAX_SOURCE_BYTES = 400_000


class InputTooLarge(ValueError):  # noqa: N818
    """The sources do not fit one request; we do not truncate silently, so the LLM stage is skipped as UNKNOWN."""


def strip_comments(src: str) -> str:
    """Remove ``//`` and ``/* */`` comments, leaving string literals intact. Line structure is kept."""
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in "\"'":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(src[i : j + 1])
            i = j + 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            seg = src[i : n if j < 0 else j + 2]
            out.append("\n" * seg.count("\n"))
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    text = "".join(out)
    text = re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text)


def _is_project_source(path: str) -> bool:
    return not (path.startswith(("lib/", "node_modules/", "test/", "script/")) or "/test/" in path)


def source_bundle(project: Path, model: ContractModel, *, strip: bool, max_bytes: int = MAX_SOURCE_BYTES) -> str:
    """Every compiled project source the fixture uses, each under a ``// file:`` header."""
    parts: list[str] = []
    libs: set[str] = set()
    for rel in sorted(model.sources):
        if not _is_project_source(rel):
            if rel.startswith("lib/"):
                libs.add(rel.split("/")[1])
            continue
        text = (project / rel).read_text(errors="replace")
        parts.append(f"// file: {rel}\n{strip_comments(text) if strip else text}")
    if libs:
        parts.insert(0, "// dependencies (not shown; standard libraries): " + ", ".join(sorted(libs)))
    bundle = "\n\n".join(parts)
    if len(bundle.encode()) > max_bytes:
        raise InputTooLarge(f"project sources are {len(bundle.encode())} bytes (limit {max_bytes})")
    return bundle


_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")


def fixture_view(fixture: ContractDef, source: bytes, *, strip: bool) -> str:
    """The fixture contract reduced to what deploys the system: declarations, ``setUp`` and what ``setUp`` calls."""
    members = fixture.members
    if not members:
        raise ValueError(f"{fixture.name}: no AST members recorded")

    def text(span_start: int, span_len: int) -> str:
        return source[span_start : span_start + span_len].decode(errors="replace")

    fns = {name: (s.start, s.length) for kind, name, s in members if kind == "FunctionDefinition" and name}
    if "setUp" not in fns:
        raise ValueError(f"{fixture.name}: no setUp function in the fixture contract itself")
    keep_fns = {"setUp"}
    frontier = ["setUp"]
    while frontier:
        body = text(*fns[frontier.pop()])
        for callee in _CALL.findall(body):
            if callee in fns and callee not in keep_fns and not callee.startswith(("test", "_isSolved")):
                keep_fns.add(callee)
                frontier.append(callee)
    kept: list[str] = []
    for kind, name, s in members:
        if kind == "FunctionDefinition" and name not in keep_fns:
            continue
        if kind in {"ModifierDefinition", "UsingForDirective"}:
            continue
        kept.append("    " + text(s.start, s.length))
    first = min(s.start for _, _, s in members)
    header = source[:first].decode(errors="replace")
    header = header[header.rfind("contract ") :] if "contract " in header else f"contract {fixture.name} {{\n"
    view = f"// file: {fixture.source} (fixture view: declarations, setUp and helpers setUp calls)\n"
    view += header.rstrip() + "\n" + "\n\n".join(kept) + "\n}\n"
    return strip_comments(view) if strip else view
