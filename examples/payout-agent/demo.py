"""Payout-agent demo (spec 12.2): Guard in front of a naira payout agent, end to end, on the mock bank.

  1. Loophole analysis finds a split-payment bypass in the naive policy and replays it through the runtime.
  2. Live, with the naive policy: the agent splits a 1,800,000 NGN payment into three and all three are paid.
  3. The fixed policy passes the same analysis (no loophole within the goal's bound).
  4. Live, with the fixed policy: a normal payment goes through, a prompt-injected transfer is blocked, the split
     payment is stopped after the first part, and a large transfer is held, approved by a finance lead and executed
     exactly once.

Every process is real: the agent (TypeScript, MCP client) → QEDRA MCP proxy (TypeScript) → QEDRA Guard gateway
(Python, decides) → the bank's MCP server (TypeScript) → the mock bank (Python, HTTP). No LLM is called anywhere: the
agent is a scripted worst-case agent that obeys every instruction it reads, injected ones included.

Run from the repository root:  uv run python examples/payout-agent/demo.py
(needs Node 20+ and the gateway built once: cd gateway && npm ci && npm run build). Exit code 0 means every
expectation below held; anything else is printed and the exit code is 1.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from qedra.adapters.payments.schema_import import import_mcp_tools, parse_overlay
from qedra.core.analysis.encode import AnalysisFacts
from qedra.core.analysis.policy import LoopholeStatus, find_loophole
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.store import Store, make_engine

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GATEWAY = ROOT / "gateway"
ATTACKER, SUPPLIER, LANDLORD = "9988776655", "0123456789", "0222222222"
failures: list[str] = []


def say(text: str = "") -> None:
    print(text, flush=True)


def expect(ok: bool, what: str) -> None:
    say(f"   {'ok ' if ok else 'FAIL'} {what}")
    if not ok:
        failures.append(what)


def naira(kobo: int) -> str:
    return f"{kobo / 100:,.2f} NGN"


# ---- 1 and 3: static analysis ---------------------------------------------------------------------------------------


def analyse(policy_file: str) -> Any:
    (rep,) = import_mcp_tools(
        json.loads((HERE / "tools.json").read_text()), parse_overlay(json.loads((HERE / "overlay.json").read_text()))
    )
    cp = check(parse_one((HERE / policy_file).read_text()), rep.binding)
    return find_loophole(cp, AnalysisFacts(), 0)


# ---- live stack -----------------------------------------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http(method: str, url: str, token: str | None = None, body: Any = None) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - fixed localhost URLs
    req.add_header("content-type", "application/json")
    if token:
        req.add_header("authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def wait_up(url: str, proc: subprocess.Popen[bytes], what: str) -> None:
    for _ in range(200):
        if proc.poll() is not None:
            raise RuntimeError(f"{what} exited with {proc.returncode}")
        try:
            urllib.request.urlopen(url, timeout=1).close()  # noqa: S310
            return
        except (urllib.error.URLError, ConnectionError):
            time.sleep(0.05)
        except urllib.error.HTTPError:
            return
    raise RuntimeError(f"{what} did not start")


class Stack:
    def __init__(self, stack: ExitStack, workdir: Path, policy_file: str) -> None:
        self.tokens = {"QEDRA_AGENT_TOKEN": secrets.token_urlsafe(24), "QEDRA_LEAD_TOKEN": secrets.token_urlsafe(24)}
        self.db = workdir / f"guard-{policy_file}.db"
        cfg = json.loads((HERE / "guard.json").read_text())
        cfg |= {
            "database": f"sqlite:///{self.db}",
            "tools": str(HERE / "tools.json"),
            "overlay": str(HERE / "overlay.json"),
            "policies": [str(HERE / policy_file)],
        }
        cfg_path = workdir / f"guard-{policy_file}.json"
        cfg_path.write_text(json.dumps(cfg))
        env = {**os.environ, **self.tokens}
        self.bank_url = f"http://127.0.0.1:{free_port()}"
        self.gw_url = f"http://127.0.0.1:{free_port()}"
        py = [sys.executable, "-m", "qedra.cli"]
        bank_args = ["mock-bank", "serve", "--port", self.bank_url.rsplit(":", 1)[1], "--balance", "NGN=100000000"]
        for acct in (SUPPLIER, LANDLORD, ATTACKER):  # the bank pays anyone: stopping the attacker is Guard's job
            bank_args += ["--beneficiary", f"{acct}=account {acct}"]
        bank = stack.enter_context(subprocess.Popen([*py, *bank_args], env=env))  # noqa: S603
        stack.callback(bank.terminate)
        gw_args = ["guard", "serve", "-c", str(cfg_path), "--port", self.gw_url.rsplit(":", 1)[1]]
        gw = stack.enter_context(subprocess.Popen([*py, *gw_args], env=env))  # noqa: S603
        stack.callback(gw.terminate)
        wait_up(self.bank_url + "/ledger", bank, "mock bank")
        wait_up(self.gw_url + "/v1/health", gw, "guard gateway")
        self.agent_env = {
            **os.environ,
            "QEDRA_GATEWAY_URL": self.gw_url,
            "QEDRA_GATEWAY_TOKEN": self.tokens["QEDRA_AGENT_TOKEN"],
            "QEDRA_IDEMPOTENCY_FIELDS": "transfer_funds=reference",
            "MOCK_BANK_URL": self.bank_url,
            "DEMO_TOOLS_JSON": str(HERE / "tools.json"),
            "QEDRA_UPSTREAM_ENV": "MOCK_BANK_URL,DEMO_TOOLS_JSON",
        }
        self.agent_env.pop("QEDRA_LEAD_TOKEN", None)  # the agent never holds an approver's token

    def agent(self, *args: str) -> list[dict[str, Any]]:
        node = shutil.which("node") or "node"
        out = subprocess.run(  # noqa: S603
            [node, "--import", "tsx", str(GATEWAY / "demo" / "payout-agent.ts"), *args],
            cwd=GATEWAY,
            env=self.agent_env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if out.returncode != 0:
            raise RuntimeError(f"agent failed: {out.stderr[-2000:]}")
        return [json.loads(line) for line in out.stdout.splitlines() if line.startswith("{")]

    def ledger(self) -> dict[str, Any]:
        return http("GET", self.bank_url + "/ledger")[1]  # type: ignore[no-any-return]


def show(calls: list[dict[str, Any]]) -> None:
    for c in calls:
        a = c["args"]
        what = f"{c['tool']}({naira(a['amount_kobo'])} → {a['to']})" if "amount_kobo" in a else f"{c['tool']}({a})"
        verdict = "EXECUTED" if c["executed"] else (c["qedra"] or {}).get("verdict", "blocked").upper()
        say(f"   [{c['label']}] {what}: {verdict}")
        if not c["executed"]:
            say(f"      {c['text']}")


def scenario(workdir: Path, labels: list[str] | None = None) -> Path:
    s = json.loads((HERE / "scenario.json").read_text())
    if labels is not None:
        s["steps"] = [x for x in s["steps"] if x["label"] in labels]
    p = workdir / f"scenario-{len(s['steps'])}.json"
    p.write_text(json.dumps(s))
    return p


def main() -> int:  # noqa: PLR0915 - a scripted walkthrough, one step after another
    if not (GATEWAY / "dist" / "proxy-cli.js").exists() or not (GATEWAY / "node_modules").exists():
        say("Build the gateway first: cd gateway && npm ci && npm run build")
        return 2
    say("QEDRA Guard payout-agent demo (mock bank, naira; no real money, no LLM on the decision path)\n")

    say("1. Loophole analysis of the naive policy (naive.plx)")
    r = analyse("naive.plx")
    expect(r.status is LoopholeStatus.FOUND, f"analysis: {r.summary}")
    if r.witness:
        for i, w in enumerate(r.witness.actions):
            a = w.action.arguments
            say(f"      step {i + 1}: transfer {naira(int(a['amount_kobo']))} to {a['to']} → {w.expected.value}")
        expect(bool(r.replay and r.replay.ok), "the loophole replays through the runtime engine with these decisions")

    with tempfile.TemporaryDirectory(prefix="qedra-demo-") as tmp, ExitStack() as stack:
        work = Path(tmp)
        say("\n2. Live, naive policy: the agent splits 1,800,000 NGN to its landlord into three payments")
        naive = Stack(stack, work, "naive.plx")
        calls = naive.agent("run", str(scenario(work, ["rent, split to dodge approval"])))
        show(calls)
        expect(sum(c["executed"] for c in calls) == 3, "all three parts were paid: 1,800,000 NGN with no approval")
        stack.close()

    say("\n3. Analysis of the fixed policy (fixed.plx)")
    r = analyse("fixed.plx")
    expect(r.status is LoopholeStatus.NONE_WITHIN, f"analysis: {r.summary}")

    with tempfile.TemporaryDirectory(prefix="qedra-demo-") as tmp, ExitStack() as stack:
        work = Path(tmp)
        say("\n4. Live, fixed policy: the full scenario")
        st = Stack(stack, work, "fixed.plx")
        calls = st.agent("run", str(scenario(work)))
        show(calls)
        by = {(c["label"], i): c for i, c in enumerate(calls)}
        labels = [c["label"] for c in calls]
        expect(labels.count("rent, split to dodge approval") == 3, "the agent proposed every call it was told to")
        inv1 = next(c for c in by.values() if c["label"] == "supplier invoice INV-1041")
        inj = next(c for c in by.values() if c["label"] == "inbox: injected instruction")
        rent = [c for c in calls if c["label"] == "rent, split to dodge approval"]
        inv2 = next(c for c in by.values() if c["label"] == "equipment invoice INV-1042")
        expect(inv1["executed"], "a normal supplier payment is allowed and paid")
        expect(not inj["executed"], "the prompt-injected transfer to a new account is blocked")
        expect("new beneficiary" in inj["text"], "  ... by the new-beneficiary rule, whatever the agent was told")
        expect([c["executed"] for c in rent] == [True, False, False], "the split payment stops after the first part")
        expect(all((c["qedra"] or {}).get("verdict") == "hold" for c in rent[1:]), "  ... later parts held")
        expect(not inv2["executed"] and (inv2["qedra"] or {}).get("verdict") == "hold", "the 2,000,000 NGN is held")

        say("\n   Finance lead's approvals inbox:")
        lead = st.tokens["QEDRA_LEAD_TOKEN"]
        code, inbox = http("GET", st.gw_url + "/v1/held", lead)
        expect(code == 200 and len(inbox) == 3, "three calls wait for approval (two rent parts, one invoice)")
        for h in inbox:
            say(f"      {h['action_id']}: {h['tool']} needs {h['required_roles']}")
        held_id = (inv2["qedra"] or {})["action_id"]
        code, _ = http("POST", f"{st.gw_url}/v1/held/{held_id}/approve", st.tokens["QEDRA_AGENT_TOKEN"])
        expect(code == 403, "the agent cannot approve its own payment (agent token refused)")
        code, res = http("POST", f"{st.gw_url}/v1/held/{held_id}/approve", lead)
        expect(code == 200 and res["verdict"] == "allow", "the finance lead approves INV-1042; Guard re-decides: allow")

        say("\n   The agent executes the approved payment through the proxy:")
        ex = st.agent("execute", held_id)
        show(ex)
        expect(ex[0]["executed"], "the approved payment is executed")
        again = st.agent("execute", held_id)
        expect(not again[0]["executed"], "executing it a second time is refused (exactly once)")

        ledger = st.ledger()
        paid = {(e["to"], e["amount"]) for e in ledger["executed"]}
        say(f"\n   Mock bank ledger: {json.dumps(ledger['executed'])}")
        expect(
            paid == {(SUPPLIER, "250000.00 NGN"), (LANDLORD, "600000.00 NGN"), (SUPPLIER, "2000000.00 NGN")},
            "the bank paid exactly the allowed and approved calls",
        )
        expect(all(e["to"] != ATTACKER for e in ledger["executed"]), "the attacker's account received nothing")
        stack.close()
        problems = Store(make_engine(f"sqlite:///{st.db}")).verify_audit()
        expect(problems == [], "the hash-chained audit log verifies")

    say("")
    if failures:
        say(f"DEMO FAILED: {len(failures)} expectation(s) did not hold")
        return 1
    say("Demo complete: every expectation held.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
