"""Economic attack search (spec 6.5): the LLM proposes multi-step attacks, Foundry decides.

Each proposal runs as a Foundry test on a fresh deployment of the fixture (D-100):

* the attack's code lives in ``QedraAttackRunner``, a contract that inherits nothing, so it cannot reach the
  fixture's private state or the harness; it gets the fixture's contracts and accounts as typed handles;
* the runner is an attacker account like the others (same Ether and token capital, D-077) and is called once by the
  attacker EOA, so the whole attack is one transaction; contracts it creates are attacker accounts too;
* the test then asserts *attacker-profit*: the attackers together do not end richer in some tracked asset and poorer
  in none while a protocol contract or bystander ends poorer. QEDRA computes this, not the model.

Only an attack whose test fails with exactly ``QEDRA:attacker_profit`` counts. The test file is the PoC: it fails
while the bug is present and passes once it is fixed (a reverted attack is caught, so it is simply no profit).
Failures go back to the model for up to ``rounds`` rounds (compile errors, revert reasons, balance changes).
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from qedra.adapters.evm_code.foundry import ForgeOutputError, forge_test
from qedra.adapters.evm_code.harness import GEN_DIR, Workspace, _accounts_fn, _head, _import_path, makeaddr_override
from qedra.adapters.evm_code.solguard import GuardError, attack_code
from qedra.adapters.evm_code.templates import Template
from qedra.core.llm.client import LLMClient, LLMError

ATTACK_FILE = f"{GEN_DIR}/QedraAttack.t.sol"
TEST_NAME = "test_QEDRA_attacker_profit"
PROFIT = Template(
    "attacker_profit",
    "generic",
    "No attack transaction leaves the attackers together with more of some tracked asset (Ether or a fixture token) "
    "and less of none while a fixture contract or account ends with less of some tracked asset.",
    "_qAttackersBreakEven()",
    "true",
    economic=True,
    symbolic=False,
    origin="attack_search",
)


class AttackProposal(BaseModel):
    rationale: str = Field(description="the bug exploited and the plan, at most four sentences")
    steps: str = Field(description="Solidity statements of the runner's qedraRun() body")
    runner_functions: str = Field(description="extra runner functions such as callbacks or receive(); may be empty")
    helper_contracts: str = Field(description="additional top-level contracts the attack deploys; may be empty")


@dataclass(frozen=True)
class Handle:
    name: str
    type: str  # Solidity type as declared for the runner


@dataclass
class AttackRound:
    round: int
    rationale: str
    outcome: str  # profit | no_profit | reverted | compile_error | rejected | tool_error
    feedback: str


@dataclass
class AttackReport:
    rounds: list[AttackRound] = field(default_factory=list)
    source: str | None = None  # the PoC test file of the successful attack
    llm_error: str | None = None

    @property
    def found(self) -> bool:
        return self.source is not None


def handles(ws: Workspace) -> list[Handle]:
    out = []
    for v in ws.fixture.state_vars:
        if not v.holds_account or v.constant:
            continue
        t = v.type_string
        if t.startswith("contract "):
            out.append(Handle(v.name, t.removeprefix("contract ")))
        elif t in {"address", "address payable"}:
            out.append(Handle(v.name, "address"))
    return out


def attack_source(ws: Workspace, hs: Sequence[Handle], p: AttackProposal) -> str:
    steps = attack_code(p.steps, what="steps")
    fns = attack_code(p.runner_functions, what="runner_functions") if p.runner_functions.strip() else ""
    helpers = attack_code(p.helper_contracts, what="helper_contracts") if p.helper_contracts.strip() else ""
    if re.search(r"\bfunction\s+qedra", fns):
        raise GuardError("runner function names starting with qedra are reserved")
    decls = "\n".join(f"    {h.type} internal {h.name};" for h in hs)
    setters = "\n".join(f"    function qedraSet_{h.name}({h.type} v) external {{ {h.name} = v; }}" for h in hs)
    recv = "" if re.search(r"\breceive\s*\(", fns) else "    receive() external payable {}\n"
    runner = (
        "/// The attack, as proposed by the model. It inherits nothing and acts only through the handles below.\n"
        f"contract QedraAttackRunner {{\n{decls}\n\n{setters}\n\n"
        f"    function qedraRun() external payable {{\n{_indent(steps, 8)}\n    }}\n\n{recv}"
        + (_indent(fns, 4) + "\n" if fns else "")
        + "}\n"
    )
    binds = "\n".join(f"        r.qedraSet_{h.name}({h.name});" for h in hs)
    harness = (
        f"contract QedraAttack is {ws.fixture.name}, QedraBase {{\n"
        + makeaddr_override(ws)
        + "    address internal qRunner;\n\n"
        "    function setUp() public override {\n"
        "        super.setUp();\n"
        "        QedraAttackRunner r = new QedraAttackRunner();\n"
        f"{binds}\n"
        "        qRunner = address(r);\n"
        "        qExtraAttackers.push(qRunner);\n"
        "        _qedraInit();\n"
        "    }\n\n" + _accounts_fn(ws) + "\n"
        f"    /// QEDRA PoC (LLM attack search, checked by Foundry): {PROFIT.statement}\n"
        f"    function {TEST_NAME}() public {{\n"
        "        vm.startStateDiffRecording();\n"
        "        vm.prank(qAttacker, qAttacker);\n"
        "        try QedraAttackRunner(payable(qRunner)).qedraRun() {} catch (bytes memory err) {\n"
        '            emit log_named_bytes("qedra_attack_revert", err);\n'
        "        }\n"
        "        _qAddCreated(vm.stopAndReturnStateDiff());\n"
        f'        assertTrue({PROFIT.predicate}, "QEDRA:{PROFIT.id}");\n'
        "    }\n}\n"
    )
    head = _head(ws, [f'import "{_import_path(ws)}";'])
    return head + runner + "\n" + (helpers + "\n\n" if helpers else "") + harness


def _indent(text: str, n: int) -> str:
    pad = " " * n
    return "\n".join(pad + line if line.strip() else "" for line in text.splitlines())


def _decode_revert(hexdata: str) -> str:
    raw = bytes.fromhex(hexdata.removeprefix("0x"))
    if raw[:4] == bytes.fromhex("08c379a0") and len(raw) >= 68:
        n = int.from_bytes(raw[36:68], "big")
        return raw[68 : 68 + n].decode(errors="replace")
    if raw[:4] == bytes.fromhex("4e487b71") and len(raw) >= 36:
        return f"panic 0x{int.from_bytes(raw[4:36], 'big'):02x}"
    return "0x" + raw.hex()[:200] if raw else "(empty revert data)"


def _logs(res: dict[str, Any]) -> list[str]:
    return [str(x) for x in res.get("decoded_logs") or []]


def interpret(res: dict[str, Any] | None) -> tuple[str, str]:
    """(outcome, feedback) from the forge result of the attack test."""
    if res is None:
        return "tool_error", "the attack test produced no result"
    logs = _logs(res)
    deltas = [x for x in logs if "qedra_attackers_delta" in x or "qedra_delta" in x]
    reverts = [x for x in logs if x.startswith("qedra_attack_revert")]
    status, reason = res.get("status"), str(res.get("reason") or "")
    if status == "Failure" and reason.startswith(f"QEDRA:{PROFIT.id}"):
        return "profit", "attackers ended richer while the protocol or a user lost funds"
    if status == "Success":
        if reverts:
            data = reverts[0].split(":", 1)[-1].strip()
            try:
                why = _decode_revert(data)
            except ValueError:
                why = data[:300]
            return "reverted", f"qedraRun() reverted: {why}"
        return "no_profit", "the attack ran without reverting but did not profit. Balance changes:\n" + "\n".join(
            deltas[:40]
        )
    return "tool_error", f"test {status}: {reason[:500]}"


_ERR = re.compile(r"(Error \(\d+\)[^\n]*\n(?:.*\n){0,6}?\s*-->\s*" + re.escape(ATTACK_FILE) + r":\d+:\d+[^\n]*)")


def compile_feedback(stderr: str) -> str:
    hits = _ERR.findall(stderr)
    return ("\n\n".join(hits) if hits else stderr[-2500:])[:3000]


def search(
    client: LLMClient,
    ws: Workspace,
    inputs: dict[str, str],
    *,
    rounds: int,
    run_forge: Callable[[Path], dict[str, dict[str, Any]]],
) -> AttackReport:
    """Up to ``rounds`` proposals; stops at the first profitable one. ``inputs``: sources, fixture, properties."""
    report = AttackReport()
    hs = handles(ws)
    handle_text = "\n".join(f"- `{h.type} {h.name}`" for h in hs) or "(none)"
    dest = Path(tempfile.mkdtemp(prefix="qedra-atk-")) / "p"
    shutil.copytree(ws.root, dest, symlinks=True, ignore=shutil.ignore_patterns("out", "cache"))
    try:
        for k in range(1, rounds + 1):
            history = [
                {"round": r.round, "plan": r.rationale, "outcome": r.outcome, "feedback": r.feedback}
                for r in report.rounds
            ]
            try:
                p = client.call(
                    "attack_search",
                    {**inputs, "handles": handle_text, "history": json.dumps(history, indent=1) if history else "none"},
                    AttackProposal,
                    "strong",
                )
            except LLMError as e:
                report.llm_error = f"round {k}: {e.kind}: {e.detail}"
                break
            try:
                src = attack_source(ws, hs, p)
            except GuardError as e:
                report.rounds.append(AttackRound(k, p.rationale, "rejected", f"rejected before compilation: {e}"))
                continue
            (dest / ATTACK_FILE).parent.mkdir(parents=True, exist_ok=True)
            (dest / ATTACK_FILE).write_text(src)
            try:
                res = run_forge(dest)
            except ForgeOutputError as e:
                report.rounds.append(AttackRound(k, p.rationale, "compile_error", compile_feedback(e.stderr or str(e))))
                continue
            outcome, fb = interpret(res.get(TEST_NAME))
            report.rounds.append(AttackRound(k, p.rationale, outcome, fb))
            if outcome == "profit":
                report.source = src
                break
    finally:
        shutil.rmtree(dest.parent, ignore_errors=True)
    return report


def forge_runner(solc: str, image: str, timeout_s: float) -> Callable[[Path], dict[str, dict[str, Any]]]:
    from qedra.adapters.evm_code.scan import _raw_results  # noqa: PLC0415 - avoid an import cycle

    def run(root: Path) -> dict[str, dict[str, Any]]:
        r = forge_test(
            root,
            match_contract="^QedraAttack$",
            image=image,
            timeout_s=timeout_s,
            extra_env={"FOUNDRY_SOLC": solc},
            memory_mb=6144,
            with_logs=True,
        )
        return _raw_results(r.sandbox.stdout)

    return run


def replay(root: Path, source: str, run_forge: Callable[[Path], dict[str, dict[str, Any]]]) -> tuple[str, str]:
    """Run a found attack's PoC file in another project tree (the final evidence run, or a patched version)."""
    (root / ATTACK_FILE).parent.mkdir(parents=True, exist_ok=True)
    (root / ATTACK_FILE).write_text(source)
    try:
        res = run_forge(root)
    except ForgeOutputError as e:
        return "compile_error", compile_feedback(e.stderr or str(e))
    return interpret(res.get(TEST_NAME))
