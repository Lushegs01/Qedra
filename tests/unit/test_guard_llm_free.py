"""M7 gate, LLM-free invariant (spec 5.4: no LLM on Guard's runtime decision path).

1. Import graph: no module on Guard's decision path imports ``qedra.core.llm``, directly or through any chain of
   ``qedra`` imports. Checked statically from the source (so a lazy import inside a function counts too), and the
   TypeScript gateway is checked to import nothing but its own files, the MCP SDK and Node built-ins.
2. Runtime: with every LLM provider and client entry point replaced by a counter, allowed, denied and held decisions
   (through the service, the decorator and the HTTP gateway) make zero LLM calls.
"""

from __future__ import annotations

import ast
import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from qedra.adapters.payments.decorator import GuardDeniedError, GuardHeldError
from qedra.core.llm import client as llm_client
from qedra.core.llm import providers as llm_providers
from tests.unit.test_gateway import AGENT, LEAD_T, body, h
from tests.unit.test_gateway import gw as gw  # noqa: PLC0414 - re-export the fixture
from tests.unit.test_guard_service import LEAD, NEW, OLD, naira
from tests.unit.test_guard_service import env as env  # noqa: PLC0414 - re-export the fixture

ROOT = Path(__file__).resolve().parents[2]
DECISION_PATH = ("qedra/core/runtime", "qedra/core/plx", "qedra/adapters/payments", "qedra/adapters/evm_tx")
FORBIDDEN = "qedra.core.llm"


def _module(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: Path) -> set[str]:
    """Every ``qedra`` module named by an import anywhere in the file (top level or inside functions)."""
    mod = _module(path)
    pkg = mod if path.name == "__init__.py" else mod.rsplit(".", 1)[0]
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg.split(".")
                base = base[: len(base) - (node.level - 1)]
                name = ".".join([*base, node.module] if node.module else base)
            else:
                name = node.module or ""
            out.add(name)
            out |= {f"{name}.{a.name}" for a in node.names}
    return {m for m in out if m == "qedra" or m.startswith("qedra.")}


def _source(mod: str) -> Path | None:
    p = ROOT / Path(*mod.split("."))
    if (p / "__init__.py").exists():
        return p / "__init__.py"
    if p.with_suffix(".py").exists():
        return p.with_suffix(".py")
    return None


def _closure(start: Path) -> dict[str, list[str]]:
    """Reachable qedra modules from ``start``, each with the import chain that reaches it."""
    first = _module(start)
    seen: dict[str, list[str]] = {first: [first]}
    todo = [first]
    while todo:
        cur = todo.pop()
        src = _source(cur)
        if src is None:
            continue
        for m in _imports(src):
            # importing a module also runs its packages' __init__ files
            parts = m.split(".")
            for k in range(1, len(parts) + 1):
                sub = ".".join(parts[:k])
                if sub not in seen and _source(sub) is not None:
                    seen[sub] = [*seen[cur], sub]
                    todo.append(sub)
    return seen


def _decision_path_files() -> list[Path]:
    return sorted(p for d in DECISION_PATH for p in (ROOT / d).rglob("*.py"))


@pytest.mark.parametrize("path", _decision_path_files(), ids=lambda p: str(p.relative_to(ROOT)))
def test_no_decision_path_module_reaches_the_llm_layer(path: Path) -> None:
    bad = {m: chain for m, chain in _closure(path).items() if m == FORBIDDEN or m.startswith(FORBIDDEN + ".")}
    assert not bad, f"{path.relative_to(ROOT)} reaches the LLM layer: {' -> '.join(next(iter(bad.values())))}"


def test_the_import_graph_check_catches_a_violation() -> None:
    """Sanity: the same analysis flags a decision-path module that imports the LLM layer (even lazily)."""
    fake = ROOT / "qedra" / "adapters" / "payments" / "_llm_probe_for_test.py"
    fake.write_text("def f():\n    from qedra.core.llm import client\n    return client\n")
    try:
        assert FORBIDDEN + ".client" in _closure(fake)
    finally:
        fake.unlink()


_TS_IMPORT = re.compile(r"""^\s*(?:import|export)\s[^;]*?from\s+["']([^"']+)["']|import\(\s*["']([^"']+)["']""", re.M)


def test_typescript_gateway_imports_nothing_but_the_mcp_sdk_and_node() -> None:
    allowed = re.compile(r"^(\./|\.\./|@modelcontextprotocol/sdk/|node:)")
    bad = []
    for f in sorted((ROOT / "gateway" / "src").rglob("*.ts")):
        for m in _TS_IMPORT.finditer(f.read_text()):
            spec = m.group(1) or m.group(2)
            if not allowed.match(spec):
                bad.append(f"{f.name}: {spec}")
    assert bad == []
    deps = json.loads((ROOT / "gateway" / "package.json").read_text()).get("dependencies", {})
    assert set(deps) <= {"@modelcontextprotocol/sdk", "zod"}


# ---- runtime: zero LLM invocations ---------------------------------------------------------------------------------


@pytest.fixture
def llm_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def counter(name: str) -> Any:
        def f(*_: Any, **__: Any) -> Any:
            calls.append(name)
            raise AssertionError(f"LLM invoked on the Guard decision path: {name}")

        return f

    for cls in (llm_providers.AnthropicProvider, llm_providers.OpenAICompatibleProvider):
        for meth in ("__init__", "complete", "count_prompt_tokens"):
            monkeypatch.setattr(cls, meth, counter(f"{cls.__name__}.{meth}"))
    monkeypatch.setattr(llm_client.LLMClient, "__init__", counter("LLMClient.__init__"))
    monkeypatch.setattr(llm_client, "client_from_env", counter("client_from_env"))
    return calls


def test_decorator_decisions_make_no_llm_calls(env: Any, llm_calls: list[str]) -> None:
    svc, bank, pay, clock = env
    pay(naira(1_000), OLD, "a")  # allowed
    with pytest.raises(GuardDeniedError):
        pay(naira(10), NEW, "d")  # denied
    with pytest.raises(GuardHeldError) as e:
        pay(naira(2_000_000), OLD, "h")  # held
    clock.now += timedelta(minutes=1)
    svc.approve("t1", e.value.action_id, LEAD)  # re-decided at approval
    pay.execute_approved(e.value.action_id)
    assert len(bank.executed()) == 2
    assert llm_calls == []


def test_gateway_decisions_make_no_llm_calls(gw: Any, llm_calls: list[str]) -> None:
    c, _, _, clock = gw
    assert c.post("/v1/tools/transfer_funds", json=body(naira(10), ref="a"), headers=h(AGENT)).status_code == 200
    assert c.post("/v1/tools/transfer_funds", json=body(naira(10), NEW, "d"), headers=h(AGENT)).status_code == 403
    held = c.post("/v1/tools/transfer_funds", json=body(naira(2_000_000), ref="h"), headers=h(AGENT))
    assert held.status_code == 202
    clock.now += timedelta(minutes=1)
    assert c.post(f"/v1/held/{held.json()['action_id']}/approve", headers=h(LEAD_T)).status_code == 200
    assert llm_calls == []
