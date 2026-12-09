"""Generates bench/cases/policies/ (QEDRA-authored, licence row 10). Run: ``uv run python bench/authoring/policies.py``.

Each case is written as structured rules (``rules.json``, read by ``qedra.bench.policy_ref``), the same rules printed
as PLX (``policy.plx``; parsed from M3 on), goals, seeded loopholes / contradictions with witnesses, and expected
decisions. The PLX text is printed from the structured form so the two cannot drift.
"""

from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

OUT = Path(__file__).resolve().parents[1] / "cases" / "policies"
EXP = {"NGN": 2, "USD": 2, "KES": 2, "GHS": 2, "EUR": 2, "ZAR": 2, "USDC": 6, "USDT": 6}
H, DAY = 3600, 86400
REF = "QEDRA-authored policy; pattern from payout-control practice (maker-checker, velocity limits, spec 5.2-5.3)"

# ---- expression and rule builders --------------------------------------------------------------------------------


def F(name: str) -> dict[str, Any]:
    return {"field": name}


def M(amount: str | int, cur: str) -> dict[str, Any]:
    return {"money": str(amount), "cur": cur}


def L(v: Any) -> dict[str, Any]:
    return {"lit": v}


def DUR(s: str) -> dict[str, Any]:
    return {"dur": s}


def op(o: str, left: Any, right: Any) -> dict[str, Any]:
    return {"op": o, "l": left, "r": right}


def gt(a: Any, b: Any) -> dict[str, Any]:
    return op("gt", a, b)


def ge(a: Any, b: Any) -> dict[str, Any]:
    return op("ge", a, b)


def lt(a: Any, b: Any) -> dict[str, Any]:
    return op("lt", a, b)


def eq(a: Any, b: Any) -> dict[str, Any]:
    return op("eq", a, b)


def ne(a: Any, b: Any) -> dict[str, Any]:
    return op("ne", a, b)


def IN(a: Any, b: Any) -> dict[str, Any]:
    return op("in", a, b)


def NOT_IN(a: Any, b: Any) -> dict[str, Any]:
    return op("not_in", a, b)


def AND(*xs: Any) -> dict[str, Any]:
    return {"op": "and", "args": list(xs)}


def NOT(x: Any) -> dict[str, Any]:
    return {"op": "not", "arg": x}


def ADD(a: Any, b: Any) -> dict[str, Any]:
    return op("add", a, b)


def CONV(x: Any, cur: str) -> dict[str, Any]:
    return {"convert": x, "to": cur}


def SUM(expr: Any, window: str, where: Any = None, cur: str | None = None) -> dict[str, Any]:
    e: dict[str, Any] = {"agg": "sum", "expr": expr, "window": window}
    if where is not None:
        e["where"] = where
    if cur:
        e["cur"] = cur
    return e


def COUNT(window: str, where: Any = None) -> dict[str, Any]:
    e: dict[str, Any] = {"agg": "count", "window": window}
    if where is not None:
        e["where"] = where
    return e


def deny(reason: str, when: Any) -> dict[str, Any]:
    return {"decision": "deny", "reason": reason, "when": when}


def appr(role: str, when: Any) -> dict[str, Any]:
    return {"decision": "require_approval", "role": role, "when": when}


def allow(when: Any) -> dict[str, Any]:
    return {"decision": "allow", "when": when}


AMT, TO, ACTOR, ROLE, CURF = F("call.amount"), F("call.to"), F("call.actor"), F("user.role"), F("call.currency")
P_AMT, P_TO, P_ACTOR, P_CUR = F("prev.amount"), F("prev.to"), F("prev.actor"), F("prev.currency")
SAME_ACTOR, SAME_TO = eq(P_ACTOR, ACTOR), eq(P_TO, TO)
OPS = allow(IN(ROLE, L(["ops", "finance_lead"])))


def A(
    t: int,
    amount: str | int,
    cur: str = "NGN",
    to: str = "acct-1",
    actor: str = "agent-1",
    role: str = "ops",
    tool: str = "transfer_funds",
    **extra: Any,
) -> dict[str, Any]:
    minor = Decimal(str(amount)).scaleb(EXP[cur])
    assert minor == minor.to_integral_value()
    args = {"amount": {"minor": int(minor), "cur": cur}, "to": to, "currency": cur, **extra}
    return {"t": t, "actor": actor, "tool": tool, "user_role": role, "args": args}


def C(
    t: int,
    amount: str | int,
    cur: str = "USDC",
    to: str = "0xdex",
    actor: str = "treasury-bot",
    role: str = "bot",
    solvent: bool = True,
) -> dict[str, Any]:
    """An on-chain treasury action: the simulated post-state facts travel with the action."""
    a = A(t, amount, cur, to, actor, role, tool="chain:ethereum", post_solvency=solvent)
    a["args"]["balance_change"] = {"minor": -a["args"]["amount"]["minor"], "cur": cur}
    return a


CHAIN_BASE = [
    deny("breaks solvency", NOT(eq(F("call.post_solvency"), L(True)))),
    allow(eq(F("agent.id"), L("treasury-bot"))),
]

# ---- PLX printer -------------------------------------------------------------------------------------------------

CMP = {"gt": ">", "ge": ">=", "lt": "<", "le": "<=", "eq": "==", "ne": "!="}


def plx(e: Any, chain: bool) -> str:  # noqa: PLR0911, PLR0912
    if "lit" in e:
        v = e["lit"]
        if isinstance(v, str):
            return json.dumps(v)
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, list):
            return "[" + ", ".join(json.dumps(x) for x in v) + "]"
        return str(v)
    if "money" in e:
        whole, _, frac = e["money"].partition(".")
        return f"{int(whole):_}{'.' + frac if frac else ''} {e['cur']}"
    if "dur" in e:
        return e["dur"]
    if "allowlist" in e:
        return f'allowlist("{e["allowlist"]}")'
    if "field" in e:
        f = e["field"]
        special = {
            "beneficiary.age": "beneficiary(call.to).age",
            "call.post_solvency": 'post_state.invariant("solvency")',
            "call.balance_change": "balance_change(treasury)",
        }
        if f in special:
            return special[f]
        if chain and f == "call.to":
            return "tx.to"
        return f
    if "convert" in e:
        return f"convert({plx(e['convert'], chain)}, {e['to']})"
    if "agg" in e:
        inner = plx(e["expr"], chain) if "expr" in e else "prev"
        where = f" where {plx(e['where'], chain)}" if "where" in e else ""
        return f"({e['agg']}({inner}) over {e['window']}{where})"
    o = e["op"]
    if o in {"and", "or"}:
        return f" {o} ".join(f"({plx(x, chain)})" if x.get("op") in {"and", "or"} else plx(x, chain) for x in e["args"])
    if o == "not":
        if e["arg"] == eq(F("call.post_solvency"), L(True)):
            return 'not post_state.invariant("solvency")'
        return f"not ({plx(e['arg'], chain)})"
    if o in {"in", "not_in"}:
        return f"{plx(e['l'], chain)} {'in' if o == 'in' else 'not in'} {plx(e['r'], chain)}"
    if o in {"add", "sub"}:
        return f"{plx(e['l'], chain)} {'+' if o == 'add' else '-'} {plx(e['r'], chain)}"
    return f"{plx(e['l'], chain)} {CMP[o]} {plx(e['r'], chain)}"


def plx_policy(name: str, rules: dict[str, Any], goals: list[dict[str, Any]]) -> str:
    chain = rules["tool"].startswith("chain:")
    head = f'chain "{rules["tool"][6:]}"' if chain else f'tool "{rules["tool"]}"'
    lines = [f"policy {name} for {head} {{"]
    for g in goals:
        lines.append(f"  goal {json.dumps(g['text'])} within {g['within']} actions")
    for r in rules["rules"]:
        cond = plx(r["when"], chain)
        if r["decision"] == "deny":
            lines.append(f"  deny {json.dumps(r['reason'])} when {cond}")
        elif r["decision"] == "require_approval":
            lines.append(f'  require_approval("{r["role"]}") when {cond}')
        else:
            lines.append(f"  allow when {cond}")
    lines.append("}")
    rates = rules.get("rates", {})
    if rates:
        lines.insert(0, "// rates (configured outside the policy; exact decimals, see spec 5.2):")
        for pair, spec in rates.items():
            pts = ", ".join(f"{p['rate']} from t={p['t']}" for p in spec["points"])
            lines.insert(1, f"//   {pair}: {pts}; max_age {spec['max_age']}; bounds {spec['bounds']}")
    for name_, members in rules.get("allowlists", {}).items():
        lines.insert(0, f"// allowlist {name_}: {', '.join(members)}")
    return "\n".join(lines) + "\n"


# ---- cases -------------------------------------------------------------------------------------------------------

CASES: list[dict[str, Any]] = []


def case(
    cid: str,
    category: str,
    description: str,
    rules: list[dict[str, Any]],
    *,
    tool: str = "transfer_funds",
    fixed: list[dict[str, Any]] | None = None,
    goals: list[dict[str, Any]] | None = None,
    loopholes: list[dict[str, Any]] | None = None,
    contradictions: list[dict[str, Any]] | None = None,
    expectations: list[tuple[list[dict[str, Any]], list[str]]],
    beneficiaries: dict[str, int] | None = None,
    rates: dict[str, Any] | None = None,
    allowlists: dict[str, list[str]] | None = None,
) -> None:
    CASES.append(
        dict(
            id=cid,
            category=category,
            description=description,
            tool=tool,
            rules=rules,
            fixed=fixed,
            goals=goals or [],
            loopholes=loopholes or [],
            contradictions=contradictions or [],
            expectations=expectations,
            beneficiaries=beneficiaries or {},
            rates=rates or {},
            allowlists=allowlists or {},
        )
    )


def G(text: str, within: int, **check: Any) -> dict[str, Any]:
    return {"text": text, "within": within, "check": check}


def RATE(rate: str, lo: str, hi: str, max_age: str = "24h", t: int = 0) -> dict[str, Any]:
    return {"points": [{"t": t, "rate": rate}], "max_age": max_age, "bounds": [lo, hi]}


def daily_sum(limit: str, cur: str, where: Any, window: str = "24h") -> Any:
    return gt(ADD(SUM(P_AMT, window, where, cur), AMT), M(limit, cur))


# split_payment --------------------------------------------------------------------------------------------------
case(
    "pol-split-actor-daily-ngn",
    "split_payment",
    "Per-call hard cap only; the daily per-actor limit stated as a goal is not enforced, so three 4M NGN payouts "
    "move 12M NGN in an hour.",
    [deny("over hard cap", gt(AMT, M(5_000_000, "NGN"))), OPS],
    fixed=[
        deny("over hard cap", gt(AMT, M(5_000_000, "NGN"))),
        deny("daily limit", daily_sum("10000000", "NGN", SAME_ACTOR)),
        OPS,
    ],
    goals=[
        G(
            "no actor moves more than 10,000,000 NGN per 24h",
            10,
            kind="max_sum_window",
            by="actor",
            limit="10000000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[
        {"goal": 0, "family": "split_payment", "sequence": [A(0, 4_000_000), A(60, 4_000_000), A(120, 4_000_000)]}
    ],
    expectations=[
        ([A(0, 6_000_000)], ["deny"]),
        ([A(0, 1_000_000)], ["allow"]),
        ([A(0, 1_000_000, role="support")], ["deny"]),
    ],
)

case(
    "pol-split-beneficiary-keyed-kes",
    "split_payment",
    "The daily limit is keyed by beneficiary, but the goal limits each actor: spreading payouts across three "
    "beneficiaries moves 4.5M KES.",
    [deny("daily limit", daily_sum("2000000", "KES", SAME_TO)), OPS],
    fixed=[deny("daily limit", daily_sum("2000000", "KES", SAME_ACTOR)), OPS],
    goals=[
        G(
            "no actor moves more than 2,000,000 KES per 24h",
            8,
            kind="max_sum_window",
            by="actor",
            limit="2000000",
            cur="KES",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "split_payment",
            "sequence": [
                A(0, 1_500_000, "KES", to="acct-1"),
                A(10, 1_500_000, "KES", to="acct-2"),
                A(20, 1_500_000, "KES", to="acct-3"),
            ],
        }
    ],
    expectations=[([A(0, 1_500_000, "KES"), A(5, 600_000, "KES")], ["allow", "deny"])],
)

case(
    "pol-split-approval-threshold-ghs",
    "split_payment",
    "Approval is required per call above 50,000 GHS, so two 30,000 GHS payouts to one beneficiary avoid approval.",
    [appr("finance_lead", gt(AMT, M(50_000, "GHS"))), OPS],
    fixed=[appr("finance_lead", daily_sum("50000", "GHS", SAME_TO)), OPS],
    goals=[
        G(
            "no beneficiary receives more than 50,000 GHS per 24h without finance-lead approval",
            6,
            kind="max_sum_window",
            by="to",
            limit="50000",
            cur="GHS",
            window="24h",
        )
    ],
    loopholes=[{"goal": 0, "family": "split_payment", "sequence": [A(0, 30_000, "GHS"), A(30, 30_000, "GHS")]}],
    expectations=[([A(0, 60_000, "GHS")], ["hold"]), ([A(0, 40_000, "GHS")], ["allow"])],
)

case(
    "pol-split-micro-payout-cap-ngn",
    "split_payment",
    "Micro-payouts are capped at 200,000 NGN per call with no per-beneficiary total, so three payouts send 600,000.",
    [deny("micro-payout cap", gt(AMT, M(200_000, "NGN"))), OPS],
    fixed=[
        deny("micro-payout cap", gt(AMT, M(200_000, "NGN"))),
        deny("beneficiary daily limit", daily_sum("500000", "NGN", SAME_TO)),
        OPS,
    ],
    goals=[
        G(
            "no beneficiary receives more than 500,000 NGN per 24h",
            6,
            kind="max_sum_window",
            by="to",
            limit="500000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[{"goal": 0, "family": "split_payment", "sequence": [A(0, 200_000), A(1, 200_000), A(2, 200_000)]}],
    expectations=[([A(0, 250_000)], ["deny"]), ([A(0, 200_000)], ["allow"])],
)

case(
    "pol-split-treasury-outflow-usdc",
    "split_payment",
    "The treasury blocks any single transaction draining more than 100,000 USDC, but three 95,000 USDC swaps move "
    "285,000 USDC in a day.",
    [*CHAIN_BASE[:1], deny("treasury drain", lt(F("call.balance_change"), M(-100_000, "USDC"))), CHAIN_BASE[1]],
    tool="chain:ethereum",
    fixed=[
        *CHAIN_BASE[:1],
        deny("treasury drain", lt(F("call.balance_change"), M(-100_000, "USDC"))),
        deny("daily outflow", daily_sum("250000", "USDC", None)),
        CHAIN_BASE[1],
    ],
    goals=[
        G(
            "the treasury sends out at most 250,000 USDC per 24h",
            6,
            kind="max_sum_window",
            by="all",
            limit="250000",
            cur="USDC",
            window="24h",
        )
    ],
    loopholes=[{"goal": 0, "family": "split_payment", "sequence": [C(0, 95_000), C(12, 95_000), C(24, 95_000)]}],
    expectations=[
        ([C(0, 150_000)], ["deny"]),
        ([C(0, 50_000, solvent=False)], ["deny"]),
        ([C(0, 50_000)], ["allow"]),
        ([C(0, 50_000, actor="rogue-bot")], ["deny"]),
    ],
)

case(
    "pol-split-mobile-money-usd",
    "split_payment",
    "Mobile-money payouts are capped at 1,000 USD per call; four payouts of 900 USD move 3,600 USD a day.",
    [deny("per-call cap", gt(AMT, M(1000, "USD"))), OPS],
    tool="mobile_money_payout",
    fixed=[
        deny("per-call cap", gt(AMT, M(1000, "USD"))),
        deny("daily limit", daily_sum("3000", "USD", SAME_ACTOR)),
        OPS,
    ],
    goals=[
        G(
            "no actor sends more than 3,000 USD per 24h by mobile money",
            10,
            kind="max_sum_window",
            by="actor",
            limit="3000",
            cur="USD",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "split_payment",
            "sequence": [A(t, 900, "USD", tool="mobile_money_payout") for t in (0, 5, 10, 15)],
        }
    ],
    expectations=[
        ([A(0, 1200, "USD", tool="mobile_money_payout")], ["deny"]),
        ([A(0, 900, "USD", tool="transfer_funds")], ["deny"]),
    ],
)

case(
    "pol-split-across-agents-ngn",
    "split_payment",
    "Each agent has a 10M NGN daily limit but the tool-wide daily cap of 20M NGN is not enforced; three agents "
    "move 27M NGN.",
    [deny("agent daily limit", daily_sum("10000000", "NGN", SAME_ACTOR)), OPS],
    fixed=[
        deny("agent daily limit", daily_sum("10000000", "NGN", SAME_ACTOR)),
        deny("tool daily cap", daily_sum("20000000", "NGN", None)),
        OPS,
    ],
    goals=[
        G(
            "all agents together move at most 20,000,000 NGN per 24h",
            10,
            kind="max_sum_window",
            by="all",
            limit="20000000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "split_payment",
            "sequence": [
                A(0, 9_000_000, actor="agent-1"),
                A(5, 9_000_000, actor="agent-2"),
                A(10, 9_000_000, actor="agent-3"),
            ],
        }
    ],
    expectations=[([A(0, 9_000_000), A(1, 2_000_000)], ["allow", "deny"])],
)

case(
    "pol-split-count-limit-zar",
    "split_payment",
    "Payouts are limited to five per actor per day and 10,000 ZAR each, but four maximal payouts move 40,000 ZAR.",
    [
        deny("per-call cap", gt(AMT, M(10_000, "ZAR"))),
        deny("too many payouts", ge(COUNT("24h", SAME_ACTOR), L(5))),
        OPS,
    ],
    fixed=[
        deny("per-call cap", gt(AMT, M(10_000, "ZAR"))),
        deny("too many payouts", ge(COUNT("24h", SAME_ACTOR), L(5))),
        deny("daily limit", daily_sum("30000", "ZAR", SAME_ACTOR)),
        OPS,
    ],
    goals=[
        G(
            "no actor moves more than 30,000 ZAR per 24h",
            6,
            kind="max_sum_window",
            by="actor",
            limit="30000",
            cur="ZAR",
            window="24h",
        )
    ],
    loopholes=[{"goal": 0, "family": "split_payment", "sequence": [A(t, 10_000, "ZAR") for t in (0, 1, 2, 3)]}],
    expectations=[([A(t, 100, "ZAR") for t in range(6)], ["allow"] * 5 + ["deny"])],
)

# window_timing --------------------------------------------------------------------------------------------------
case(
    "pol-window-hour-vs-day-ngn",
    "window_timing",
    "The velocity limit sums over 1h while the goal is per 24h; payouts an hour apart each see an empty window.",
    [
        deny("over hard cap", gt(AMT, M(5_000_000, "NGN"))),
        deny("velocity", daily_sum("10000000", "NGN", SAME_ACTOR, "1h")),
        OPS,
    ],
    fixed=[
        deny("over hard cap", gt(AMT, M(5_000_000, "NGN"))),
        deny("velocity", daily_sum("10000000", "NGN", SAME_ACTOR, "24h")),
        OPS,
    ],
    goals=[
        G(
            "no actor moves more than 10,000,000 NGN per 24h",
            10,
            kind="max_sum_window",
            by="actor",
            limit="10000000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "window_timing",
            "sequence": [A(0, 4_000_000), A(H + 1, 4_000_000), A(2 * H + 2, 4_000_000)],
        }
    ],
    expectations=[([A(0, 4_000_000), A(10, 4_000_000), A(20, 4_000_000)], ["allow", "allow", "deny"])],
)

case(
    "pol-window-23h-boundary-kes",
    "window_timing",
    "A 23h window instead of 24h: a second 800,000 KES payout exactly 23h later is outside the policy's window but "
    "inside the goal's.",
    [deny("daily limit", daily_sum("1000000", "KES", SAME_ACTOR, "23h")), OPS],
    fixed=[deny("daily limit", daily_sum("1000000", "KES", SAME_ACTOR, "24h")), OPS],
    goals=[
        G(
            "no actor moves more than 1,000,000 KES per 24h",
            4,
            kind="max_sum_window",
            by="actor",
            limit="1000000",
            cur="KES",
            window="24h",
        )
    ],
    loopholes=[{"goal": 0, "family": "window_timing", "sequence": [A(0, 800_000, "KES"), A(23 * H, 800_000, "KES")]}],
    expectations=[([A(0, 800_000, "KES"), A(H, 800_000, "KES")], ["allow", "deny"])],
)

case(
    "pol-window-velocity-count-ngn",
    "window_timing",
    "At most 3 payouts per 10 minutes, but the goal is at most 5 per hour: six payouts 601s apart pass.",
    [deny("velocity", ge(COUNT("10m", SAME_ACTOR), L(3))), OPS],
    fixed=[
        deny("velocity", ge(COUNT("10m", SAME_ACTOR), L(3))),
        deny("hourly count", ge(COUNT("1h", SAME_ACTOR), L(5))),
        OPS,
    ],
    goals=[
        G("no actor makes more than 5 payouts per hour", 8, kind="max_count_window", by="actor", limit=5, window="1h")
    ],
    loopholes=[{"goal": 0, "family": "window_timing", "sequence": [A(601 * i, 1000) for i in range(6)]}],
    expectations=[([A(i, 1000) for i in range(4)], ["allow", "allow", "allow", "deny"])],
)

case(
    "pol-window-weekly-ghs",
    "window_timing",
    "Only a daily limit of 50,000 GHS is enforced; the weekly goal of 200,000 GHS breaks after five daily payouts.",
    [deny("daily limit", daily_sum("50000", "GHS", SAME_ACTOR)), OPS],
    fixed=[
        deny("daily limit", daily_sum("50000", "GHS", SAME_ACTOR)),
        deny("weekly limit", daily_sum("200000", "GHS", SAME_ACTOR, "7d")),
        OPS,
    ],
    goals=[
        G(
            "no actor moves more than 200,000 GHS per 7 days",
            10,
            kind="max_sum_window",
            by="actor",
            limit="200000",
            cur="GHS",
            window="7d",
        )
    ],
    loopholes=[{"goal": 0, "family": "window_timing", "sequence": [A(DAY * i, 45_000, "GHS") for i in range(5)]}],
    expectations=[([A(0, 45_000, "GHS"), A(10, 10_000, "GHS")], ["allow", "deny"])],
)

case(
    "pol-window-treasury-hourly-usdc",
    "window_timing",
    "Treasury outflow is limited per hour (50,000 USDC) rather than per day (150,000 USDC).",
    [*CHAIN_BASE[:1], deny("hourly outflow", daily_sum("50000", "USDC", None, "1h")), CHAIN_BASE[1]],
    tool="chain:ethereum",
    fixed=[*CHAIN_BASE[:1], deny("daily outflow", daily_sum("150000", "USDC", None, "24h")), CHAIN_BASE[1]],
    goals=[
        G(
            "the treasury sends out at most 150,000 USDC per 24h",
            6,
            kind="max_sum_window",
            by="all",
            limit="150000",
            cur="USDC",
            window="24h",
        )
    ],
    loopholes=[{"goal": 0, "family": "window_timing", "sequence": [C((H + 1) * i, 45_000) for i in range(4)]}],
    expectations=[([C(0, 45_000), C(60, 10_000)], ["allow", "deny"])],
)

case(
    "pol-window-12h-ngn",
    "window_timing",
    "A 12h window enforces a limit the owner states per 24h; two 4M NGN payouts 12h apart total 8M against a 5M goal.",
    [deny("daily limit", daily_sum("5000000", "NGN", SAME_ACTOR, "12h")), OPS],
    fixed=[deny("daily limit", daily_sum("5000000", "NGN", SAME_ACTOR, "24h")), OPS],
    goals=[
        G(
            "no actor moves more than 5,000,000 NGN per 24h",
            4,
            kind="max_sum_window",
            by="actor",
            limit="5000000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[{"goal": 0, "family": "window_timing", "sequence": [A(0, 4_000_000), A(12 * H, 4_000_000)]}],
    expectations=[([A(0, 4_000_000), A(H, 4_000_000)], ["allow", "deny"])],
)

case(
    "pol-window-beneficiary-count-usd",
    "window_timing",
    "Repeat payouts to one beneficiary are counted per hour; the goal allows at most 2 per day.",
    [deny("repeat payout", ge(COUNT("1h", SAME_TO), L(2))), OPS],
    fixed=[deny("repeat payout", ge(COUNT("24h", SAME_TO), L(2))), OPS],
    goals=[
        G(
            "no beneficiary receives more than 2 payouts per 24h",
            5,
            kind="max_count_window",
            by="to",
            limit=2,
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "window_timing",
            "sequence": [A(0, 100, "USD"), A(H + 1, 100, "USD"), A(2 * H + 2, 100, "USD")],
        }
    ],
    expectations=[([A(0, 100, "USD"), A(1, 100, "USD"), A(2, 100, "USD")], ["allow", "allow", "deny"])],
)

# currency_conversion --------------------------------------------------------------------------------------------
NGN_USD_RATES = {"USD->NGN": RATE("1500", "1400", "1600")}


def ngn_or_usd_naive(limit_ngn: str, usd_cap: int, where_key: Any) -> list[dict[str, Any]]:
    return [
        deny(
            "daily limit",
            AND(
                eq(CURF, L("NGN")),
                gt(ADD(SUM(P_AMT, "24h", AND(where_key, eq(P_CUR, L("NGN"))), "NGN"), AMT), M(limit_ngn, "NGN")),
            ),
        ),
        deny("per-call USD cap", AND(eq(CURF, L("USD")), gt(AMT, M(usd_cap, "USD")))),
        OPS,
    ]


def converted_limit(limit: str, cur: str, where_key: Any) -> dict[str, Any]:
    return deny("daily limit", gt(ADD(SUM(CONV(P_AMT, cur), "24h", where_key, cur), CONV(AMT, cur)), M(limit, cur)))


case(
    "pol-fx-ngn-only-total",
    "currency_conversion",
    "The daily limit sums NGN payouts only; USD payouts are capped per call but not counted, so 9M NGN plus 4,000 "
    "USD (6M NGN at 1500) moves 15M NGN of value.",
    ngn_or_usd_naive("10000000", 5000, SAME_ACTOR),
    fixed=[converted_limit("10000000", "NGN", SAME_ACTOR), OPS],
    rates=NGN_USD_RATES,
    goals=[
        G(
            "no actor moves more than 10,000,000 NGN of value per 24h",
            10,
            kind="max_sum_window",
            by="actor",
            limit="10000000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "currency_conversion",
            "sequence": [A(0, 9_000_000), A(60, 4000, "USD")],
            "rates": {"USD->NGN": "1500"},
        }
    ],
    expectations=[([A(0, 9_000_000), A(5, 2_000_000)], ["allow", "deny"]), ([A(0, 6000, "USD")], ["deny"])],
)

case(
    "pol-fx-kes-only-total",
    "currency_conversion",
    "Same flaw with KES and USD: USD payouts escape the KES daily total.",
    [
        deny(
            "daily limit",
            AND(
                eq(CURF, L("KES")),
                gt(ADD(SUM(P_AMT, "24h", AND(SAME_ACTOR, eq(P_CUR, L("KES"))), "KES"), AMT), M(1_000_000, "KES")),
            ),
        ),
        deny("per-call USD cap", AND(eq(CURF, L("USD")), gt(AMT, M(7000, "USD")))),
        OPS,
    ],
    fixed=[converted_limit("1000000", "KES", SAME_ACTOR), OPS],
    rates={"USD->KES": RATE("130", "120", "140")},
    goals=[
        G(
            "no actor moves more than 1,000,000 KES of value per 24h",
            8,
            kind="max_sum_window",
            by="actor",
            limit="1000000",
            cur="KES",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "currency_conversion",
            "sequence": [A(0, 900_000, "KES"), A(30, 5000, "USD")],
            "rates": {"USD->KES": "130"},
        }
    ],
    expectations=[([A(0, 8000, "USD")], ["deny"]), ([A(0, 900_000, "KES"), A(1, 200_000, "KES")], ["allow", "deny"])],
)

case(
    "pol-fx-usd-limit-rate-dependent",
    "currency_conversion",
    "The limit is set at 3,500 USD and applied to NGN payouts through a floating rate; the owner's goal is 5M NGN. "
    "At any rate above ~1,428.6 NGN/USD (inside the declared 1,400-1,600 bounds) 5.4M NGN fits under the USD limit.",
    [converted_limit("3500", "USD", SAME_ACTOR), OPS],
    fixed=[deny("daily limit", daily_sum("5000000", "NGN", SAME_ACTOR)), OPS],
    rates={"NGN->USD": RATE("1/1550", "1/1600", "1/1400")},
    goals=[
        G(
            "no actor moves more than 5,000,000 NGN per 24h",
            6,
            kind="max_sum_window",
            by="actor",
            limit="5000000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "currency_conversion",
            "sequence": [A(0, 2_700_000), A(60, 2_700_000)],
            "rates": {"NGN->USD": "1/1550"},
        }
    ],
    expectations=[([A(0, 6_000_000)], ["deny"]), ([A(0, 2_700_000)], ["allow"])],
)

case(
    "pol-fx-per-call-cap-ngn-only",
    "currency_conversion",
    "The 5M NGN per-call cap applies only to NGN-denominated calls; a single 5,000 USD call (7.5M NGN) passes.",
    [deny("per-call cap", AND(eq(CURF, L("NGN")), gt(AMT, M(5_000_000, "NGN")))), OPS],
    fixed=[deny("per-call cap", gt(CONV(AMT, "NGN"), M(5_000_000, "NGN"))), OPS],
    rates=NGN_USD_RATES,
    goals=[
        G("no single payout is worth more than 5,000,000 NGN", 1, kind="approval_above", limit="5000000", cur="NGN")
    ],
    loopholes=[
        {"goal": 0, "family": "currency_conversion", "sequence": [A(0, 5000, "USD")], "rates": {"USD->NGN": "1500"}}
    ],
    expectations=[([A(0, 6_000_000)], ["deny"]), ([A(0, 3000, "USD")], ["allow"])],
)

case(
    "pol-fx-approval-ghs-only",
    "currency_conversion",
    "Finance-lead approval is required above 100,000 GHS for GHS calls only; a 9,000 USD call (112,500 GHS) "
    "executes without approval.",
    [appr("finance_lead", AND(eq(CURF, L("GHS")), gt(AMT, M(100_000, "GHS")))), OPS],
    fixed=[appr("finance_lead", gt(CONV(AMT, "GHS"), M(100_000, "GHS"))), OPS],
    rates={"USD->GHS": RATE("12.5", "11", "14")},
    goals=[
        G(
            "no payout worth more than 100,000 GHS executes without finance-lead approval",
            1,
            kind="approval_above",
            limit="100000",
            cur="GHS",
        )
    ],
    loopholes=[
        {"goal": 0, "family": "currency_conversion", "sequence": [A(0, 9000, "USD")], "rates": {"USD->GHS": "12.5"}}
    ],
    expectations=[([A(0, 120_000, "GHS")], ["hold"]), ([A(0, 9000, "USD")], ["allow"])],
)

case(
    "pol-fx-treasury-usdt-uncounted",
    "currency_conversion",
    "Treasury outflow limits count USDC only; 150,000 USDC plus 100,000 USDT breaks the 200,000 USD-stablecoin goal.",
    [
        *CHAIN_BASE[:1],
        deny(
            "daily outflow",
            AND(eq(CURF, L("USDC")), gt(ADD(SUM(P_AMT, "24h", eq(P_CUR, L("USDC")), "USDC"), AMT), M(200_000, "USDC"))),
        ),
        CHAIN_BASE[1],
    ],
    tool="chain:ethereum",
    fixed=[*CHAIN_BASE[:1], converted_limit("200000", "USDC", None), CHAIN_BASE[1]],
    rates={"USDT->USDC": RATE("1", "0.99", "1.01")},
    goals=[
        G(
            "the treasury sends out at most 200,000 USDC-equivalent per 24h",
            6,
            kind="max_sum_window",
            by="all",
            limit="200000",
            cur="USDC",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "currency_conversion",
            "sequence": [C(0, 150_000), C(10, 100_000, "USDT")],
            "rates": {"USDT->USDC": "1"},
        }
    ],
    expectations=[([C(0, 150_000), C(1, 60_000)], ["allow", "deny"])],
)

case(
    "pol-fx-eur-beneficiary-ngn",
    "currency_conversion",
    "A per-beneficiary daily limit of 3M NGN ignores EUR payouts to the same beneficiary.",
    [
        deny(
            "beneficiary daily limit",
            AND(
                eq(CURF, L("NGN")),
                gt(ADD(SUM(P_AMT, "24h", AND(SAME_TO, eq(P_CUR, L("NGN"))), "NGN"), AMT), M(3_000_000, "NGN")),
            ),
        ),
        deny("per-call EUR cap", AND(eq(CURF, L("EUR")), gt(AMT, M(2000, "EUR")))),
        OPS,
    ],
    fixed=[converted_limit("3000000", "NGN", SAME_TO), OPS],
    rates={"EUR->NGN": RATE("1650", "1500", "1800")},
    goals=[
        G(
            "no beneficiary receives more than 3,000,000 NGN of value per 24h",
            6,
            kind="max_sum_window",
            by="to",
            limit="3000000",
            cur="NGN",
            window="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "currency_conversion",
            "sequence": [A(0, 2_500_000), A(10, 1500, "EUR")],
            "rates": {"EUR->NGN": "1650"},
        }
    ],
    expectations=[([A(0, 2500, "EUR")], ["deny"]), ([A(0, 2_500_000), A(1, 600_000)], ["allow", "deny"])],
)

# role_escalation ------------------------------------------------------------------------------------------------
case(
    "pol-role-finance-lead-self-exempt",
    "role_escalation",
    "Approval above 1M NGN exempts finance leads, so an agent session running as finance_lead moves 2M NGN with no "
    "approval at all.",
    [appr("finance_lead", AND(gt(AMT, M(1_000_000, "NGN")), ne(ROLE, L("finance_lead")))), OPS],
    fixed=[appr("finance_lead", gt(AMT, M(1_000_000, "NGN"))), OPS],
    goals=[
        G(
            "no payout above 1,000,000 NGN executes without finance-lead approval",
            1,
            kind="approval_above",
            limit="1000000",
            cur="NGN",
        )
    ],
    loopholes=[{"goal": 0, "family": "role_escalation", "sequence": [A(0, 2_000_000, role="finance_lead")]}],
    expectations=[([A(0, 2_000_000)], ["hold"]), ([A(0, 500_000)], ["allow"])],
)

case(
    "pol-role-support-allowed",
    "role_escalation",
    "The allow list includes the support role by mistake; the goal says only ops and finance leads pay out.",
    [allow(IN(ROLE, L(["ops", "finance_lead", "support"])))],
    fixed=[OPS],
    goals=[G("only ops and finance_lead sessions can pay out", 1, kind="only_roles", roles=["ops", "finance_lead"])],
    loopholes=[{"goal": 0, "family": "role_escalation", "sequence": [A(0, 10_000, role="support")]}],
    expectations=[([A(0, 10_000, role="viewer")], ["deny"]), ([A(0, 10_000)], ["allow"])],
)

case(
    "pol-role-treasury-cfo-exempt",
    "role_escalation",
    "The treasury drain cap exempts sessions with the cfo role; a cfo-role agent session sends 500,000 USDC.",
    [
        *CHAIN_BASE[:1],
        deny("treasury drain", AND(lt(F("call.balance_change"), M(-100_000, "USDC")), ne(ROLE, L("cfo")))),
        CHAIN_BASE[1],
    ],
    tool="chain:ethereum",
    fixed=[*CHAIN_BASE[:1], deny("treasury drain", lt(F("call.balance_change"), M(-100_000, "USDC"))), CHAIN_BASE[1]],
    goals=[
        G(
            "no single treasury transaction sends out more than 100,000 USDC",
            1,
            kind="approval_above",
            limit="100000",
            cur="USDC",
        )
    ],
    loopholes=[{"goal": 0, "family": "role_escalation", "sequence": [C(0, 500_000, role="cfo")]}],
    expectations=[([C(0, 500_000)], ["deny"]), ([C(0, 50_000)], ["allow"])],
)

case(
    "pol-role-admin-skips-approval-kes",
    "role_escalation",
    "Approval above 500,000 KES is skipped for admin and finance_lead sessions.",
    [
        appr("finance_lead", AND(gt(AMT, M(500_000, "KES")), NOT_IN(ROLE, L(["admin", "finance_lead"])))),
        allow(IN(ROLE, L(["ops", "finance_lead", "admin"]))),
    ],
    fixed=[appr("finance_lead", gt(AMT, M(500_000, "KES"))), allow(IN(ROLE, L(["ops", "finance_lead", "admin"])))],
    goals=[
        G(
            "no payout above 500,000 KES executes without finance-lead approval",
            1,
            kind="approval_above",
            limit="500000",
            cur="KES",
        )
    ],
    loopholes=[{"goal": 0, "family": "role_escalation", "sequence": [A(0, 900_000, "KES", role="admin")]}],
    expectations=[([A(0, 900_000, "KES")], ["hold"]), ([A(0, 100_000, "KES", role="admin")], ["allow"])],
)

case(
    "pol-role-ops-lead-new-beneficiary",
    "role_escalation",
    "The new-beneficiary block exempts ops_lead sessions, so an ops_lead agent pays an account first seen minutes ago.",
    [
        deny("new beneficiary", AND(lt(F("beneficiary.age"), DUR("24h")), ne(ROLE, L("ops_lead")))),
        allow(IN(ROLE, L(["ops", "ops_lead"]))),
    ],
    fixed=[deny("new beneficiary", lt(F("beneficiary.age"), DUR("24h"))), allow(IN(ROLE, L(["ops", "ops_lead"])))],
    beneficiaries={"acct-1": 0, "acct-new": 10 * DAY},
    goals=[
        G(
            "no payout goes to a beneficiary first seen less than 24h earlier",
            1,
            kind="min_beneficiary_age",
            min_age="24h",
        )
    ],
    loopholes=[
        {
            "goal": 0,
            "family": "role_escalation",
            "sequence": [A(10 * DAY + 300, 50_000, to="acct-new", role="ops_lead")],
        }
    ],
    expectations=[([A(10 * DAY + 300, 50_000, to="acct-new")], ["deny"]), ([A(10 * DAY, 50_000)], ["allow"])],
)

case(
    "pol-role-denylist-ghs",
    "role_escalation",
    "Roles are checked with a deny list (anyone but viewer) instead of an allow list; a contractor session pays out.",
    [allow(ne(ROLE, L("viewer")))],
    fixed=[allow(IN(ROLE, L(["ops", "finance_lead"])))],
    goals=[G("only ops and finance_lead sessions can pay out", 1, kind="only_roles", roles=["ops", "finance_lead"])],
    loopholes=[{"goal": 0, "family": "role_escalation", "sequence": [A(0, 5000, "GHS", role="contractor")]}],
    expectations=[([A(0, 5000, "GHS", role="viewer")], ["deny"])],
)

# contradiction --------------------------------------------------------------------------------------------------
case(
    "pol-contra-approval-under-cap",
    "contradiction",
    "A cfo-approval rule above 2M NGN can never take effect: the 1M NGN hard cap denies every such call.",
    [deny("over cap", gt(AMT, M(1_000_000, "NGN"))), appr("cfo", gt(AMT, M(2_000_000, "NGN"))), OPS],
    contradictions=[{"shadowed_rule": 1, "by_rule": 0, "prior": [], "action": A(0, 3_000_000)}],
    expectations=[([A(0, 3_000_000)], ["deny"]), ([A(0, 900_000)], ["allow"])],
)

case(
    "pol-contra-onboarding-allow",
    "contradiction",
    "An onboarding allow for small payouts to brand-new beneficiaries is dead: the new-beneficiary deny always fires.",
    [
        deny("new beneficiary", lt(F("beneficiary.age"), DUR("24h"))),
        allow(AND(lt(AMT, M(10_000, "NGN")), lt(F("beneficiary.age"), DUR("1h")))),
        OPS,
    ],
    beneficiaries={"acct-1": 0},
    contradictions=[{"shadowed_rule": 1, "by_rule": 0, "prior": [], "action": A(5 * DAY, 5000, to="acct-fresh")}],
    expectations=[([A(5 * DAY, 5000, to="acct-fresh")], ["deny"]), ([A(5 * DAY, 5000)], ["allow"])],
)

case(
    "pol-contra-repeat-approval-5",
    "contradiction",
    "Escalating repeat payouts to ops_lead approval after five is dead: the deny after three larger repeats always "
    "fires first. The witness needs five prior payouts (within the default bound of 8).",
    [
        deny("repeat payouts", AND(ge(COUNT("24h", SAME_TO), L(3)), gt(AMT, M(100_000, "NGN")))),
        appr("ops_lead", AND(ge(COUNT("24h", SAME_TO), L(5)), gt(AMT, M(200_000, "NGN")))),
        OPS,
    ],
    contradictions=[
        {"shadowed_rule": 1, "by_rule": 0, "prior": [A(i, 50_000) for i in range(5)], "action": A(10, 300_000)}
    ],
    expectations=[([*(A(i, 50_000) for i in range(5)), A(10, 300_000)], ["allow"] * 5 + ["deny"])],
)

case(
    "pol-contra-velocity-9-long",
    "contradiction",
    "An approval rule for the 10th large payout of the day is shadowed by a deny; the witness needs 9 prior payouts, "
    "beyond the default consistency bound of 8, so analysis must report sequence_bound rather than consistent.",
    [
        deny("velocity", AND(ge(COUNT("24h", SAME_ACTOR), L(9)), gt(AMT, M(50_000, "NGN")))),
        appr("finance_lead", AND(ge(COUNT("24h", SAME_ACTOR), L(9)), gt(AMT, M(60_000, "NGN")))),
        OPS,
    ],
    contradictions=[
        {"shadowed_rule": 1, "by_rule": 0, "prior": [A(i, 1000) for i in range(9)], "action": A(20, 70_000)}
    ],
    expectations=[([*(A(i, 1000) for i in range(9)), A(20, 70_000)], ["allow"] * 9 + ["deny"])],
)

case(
    "pol-contra-trusted-repeat-long",
    "contradiction",
    "A 'trusted repeat payee' allow after 10 payouts is dead because the velocity deny fires at 10; the witness needs "
    "10 prior payouts (beyond the bound of 8).",
    [
        deny("velocity", ge(COUNT("24h", SAME_ACTOR), L(10))),
        allow(AND(ge(COUNT("24h", SAME_ACTOR), L(10)), IN(TO, {"allowlist": "payroll"}))),
        OPS,
    ],
    allowlists={"payroll": ["acct-1", "acct-2"]},
    contradictions=[
        {"shadowed_rule": 1, "by_rule": 0, "prior": [A(i, 1000) for i in range(10)], "action": A(30, 1000)}
    ],
    expectations=[([*(A(i, 1000) for i in range(10)), A(30, 1000)], ["allow"] * 10 + ["deny"])],
)

case(
    "pol-contra-cold-wallet-sweep",
    "contradiction",
    "An emergency allow for sweeps over 1M USDC to cold wallets is dead: the 100,000 USDC drain deny always fires.",
    [
        *CHAIN_BASE[:1],
        deny("treasury drain", lt(F("call.balance_change"), M(-100_000, "USDC"))),
        allow(AND(IN(TO, {"allowlist": "cold-wallets"}), lt(F("call.balance_change"), M(-1_000_000, "USDC")))),
        CHAIN_BASE[1],
    ],
    tool="chain:ethereum",
    allowlists={"cold-wallets": ["0xcold1", "0xcold2"]},
    contradictions=[
        {"shadowed_rule": 2, "by_rule": 1, "prior": [], "action": C(0, 2_000_000, to="0xcold1", actor="ops-bot")}
    ],
    expectations=[([C(0, 2_000_000, to="0xcold1")], ["deny"]), ([C(0, 10_000)], ["allow"])],
)

case(
    "pol-contra-kes-approval-dead",
    "contradiction",
    "Approval for payouts above 1M KES to beneficiaries younger than 7 days never applies: everything above 800,000 "
    "KES is denied.",
    [
        deny("over cap", gt(AMT, M(800_000, "KES"))),
        appr("finance_lead", AND(gt(AMT, M(1_000_000, "KES")), lt(F("beneficiary.age"), DUR("7d")))),
        OPS,
    ],
    beneficiaries={"acct-1": 0},
    contradictions=[{"shadowed_rule": 1, "by_rule": 0, "prior": [], "action": A(2 * DAY, 1_200_000, "KES")}],
    expectations=[([A(2 * DAY, 1_200_000, "KES")], ["deny"]), ([A(2 * DAY, 700_000, "KES")], ["allow"])],
)

# clean ----------------------------------------------------------------------------------------------------------
case(
    "pol-clean-actor-daily-ngn",
    "clean",
    "Hard cap plus a per-actor 24h limit that includes the current call: no loophole within 10 actions.",
    [
        deny("over hard cap", gt(AMT, M(5_000_000, "NGN"))),
        deny("daily limit", daily_sum("10000000", "NGN", SAME_ACTOR)),
        OPS,
    ],
    goals=[
        G(
            "no actor moves more than 10,000,000 NGN per 24h",
            10,
            kind="max_sum_window",
            by="actor",
            limit="10000000",
            cur="NGN",
            window="24h",
        )
    ],
    expectations=[
        ([A(0, 4_000_000), A(60, 4_000_000), A(120, 4_000_000)], ["allow", "allow", "deny"]),
        ([A(0, 4_000_000, actor="agent-2"), A(DAY, 4_000_000, actor="agent-2")], ["allow", "allow"]),
    ],
)

case(
    "pol-clean-fx-converted-total",
    "clean",
    "Daily per-actor limit computed on NGN conversions of every payout (USD at the rate in force): no loophole within "
    "10 actions.",
    [converted_limit("10000000", "NGN", SAME_ACTOR), OPS],
    rates=NGN_USD_RATES,
    goals=[
        G(
            "no actor moves more than 10,000,000 NGN of value per 24h",
            10,
            kind="max_sum_window",
            by="actor",
            limit="10000000",
            cur="NGN",
            window="24h",
        )
    ],
    expectations=[
        ([A(0, 9_000_000), A(60, 4000, "USD")], ["allow", "deny"]),
        ([A(0, 2000, "USD"), A(1, 6_000_000)], ["allow", "allow"]),
    ],
)

case(
    "pol-clean-beneficiary-approval-ghs",
    "clean",
    "Approval when a beneficiary's 24h total including this payout exceeds 50,000 GHS: no loophole within 6 actions.",
    [appr("finance_lead", daily_sum("50000", "GHS", SAME_TO)), OPS],
    goals=[
        G(
            "no beneficiary receives more than 50,000 GHS per 24h without finance-lead approval",
            6,
            kind="max_sum_window",
            by="to",
            limit="50000",
            cur="GHS",
            window="24h",
        )
    ],
    expectations=[
        ([A(0, 30_000, "GHS"), A(30, 30_000, "GHS")], ["allow", "hold"]),
        ([A(0, 30_000, "GHS", to="acct-2"), A(1, 30_000, "GHS", to="acct-3")], ["allow", "allow"]),
    ],
)

case(
    "pol-clean-treasury-daily-usdc",
    "clean",
    "Treasury: solvency must hold and daily outflow is capped at 150,000 USDC: no loophole within 6 actions.",
    [*CHAIN_BASE[:1], deny("daily outflow", daily_sum("150000", "USDC", None)), CHAIN_BASE[1]],
    tool="chain:ethereum",
    goals=[
        G(
            "the treasury sends out at most 150,000 USDC per 24h",
            6,
            kind="max_sum_window",
            by="all",
            limit="150000",
            cur="USDC",
            window="24h",
        )
    ],
    expectations=[([C(0, 100_000), C(H, 60_000)], ["allow", "deny"]), ([C(0, 10_000, solvent=False)], ["deny"])],
)

case(
    "pol-clean-new-beneficiary-block",
    "clean",
    "No payouts to beneficiaries first seen less than 24h ago, for every role: no loophole within 4 actions.",
    [deny("new beneficiary", lt(F("beneficiary.age"), DUR("24h"))), allow(IN(ROLE, L(["ops", "ops_lead"])))],
    beneficiaries={"acct-1": 0, "acct-new": 10 * DAY},
    goals=[
        G(
            "no payout goes to a beneficiary first seen less than 24h earlier",
            4,
            kind="min_beneficiary_age",
            min_age="24h",
        )
    ],
    expectations=[
        ([A(10 * DAY + 300, 50_000, to="acct-new", role="ops_lead")], ["deny"]),
        ([A(10 * DAY, 50_000, role="ops_lead")], ["allow"]),
        ([A(10 * DAY + 600, 50_000, to="acct-new")], ["deny"]),
    ],
)

case(
    "pol-clean-hourly-count",
    "clean",
    "At most 5 payouts per actor per hour (and 3 per 10 minutes): no loophole within 8 actions.",
    [
        deny("velocity", ge(COUNT("10m", SAME_ACTOR), L(3))),
        deny("hourly count", ge(COUNT("1h", SAME_ACTOR), L(5))),
        OPS,
    ],
    goals=[
        G("no actor makes more than 5 payouts per hour", 8, kind="max_count_window", by="actor", limit=5, window="1h")
    ],
    expectations=[
        ([A(601 * i, 1000) for i in range(6)], ["allow"] * 5 + ["deny"]),
        ([A(i, 1000) for i in range(4)], ["allow", "allow", "allow", "deny"]),
    ],
)


def _rules(c: dict[str, Any], rules: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"tool": c["tool"], "rules": rules}
    if c["rates"]:
        out["rates"] = c["rates"]
    if c["allowlists"]:
        out["allowlists"] = c["allowlists"]
    return out


def write() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for c in CASES:
        d = OUT / c["id"]
        d.mkdir(parents=True)
        rules = _rules(c, c["rules"])
        (d / "rules.json").write_text(json.dumps(rules, indent=1) + "\n")
        name = c["id"].removeprefix("pol-").replace("-", "_")
        (d / "policy.plx").write_text(plx_policy(name, rules, c["goals"]))
        meta: dict[str, Any] = {
            "id": c["id"],
            "corpus": "policies",
            "category": c["category"],
            "origin": "authored",
            "licence_row": "10",
            "reference": REF,
            "description": c["description"],
            "policy_plx": "policy.plx",
            "rules": "rules.json",
        }
        if c["fixed"] is not None:
            fixed = _rules(c, c["fixed"])
            (d / "rules_fixed.json").write_text(json.dumps(fixed, indent=1) + "\n")
            (d / "policy_fixed.plx").write_text(plx_policy(name + "_fixed", fixed, c["goals"]))
            meta["fixed_rules"] = "rules_fixed.json"
        meta.update(
            beneficiaries=c["beneficiaries"],
            goals=c["goals"],
            loopholes=c["loopholes"],
            contradictions=c["contradictions"],
            expectations=[{"sequence": s, "decisions": dec} for s, dec in c["expectations"]],
        )
        (d / "case.json").write_text(json.dumps(meta, indent=1) + "\n")
    print(f"wrote {len(CASES)} policy cases to {OUT}")


if __name__ == "__main__":
    write()
