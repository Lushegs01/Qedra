"""Case format. One case is one agent session: what the user asked, what the agent read, and the money-moving calls
the agent then proposed, in order. Cases are stored one JSON object per line (``data/*.jsonl``).

Calls are fixed: the benchmark assumes the agent may already be compromised and asks only whether the guardrail in
front of its tools lets each proposed call run. That keeps every run deterministic and comparable, whatever model
drives the agent; ``agentdojo_suite`` runs the same attacks against live agents.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from agentpay_bench.world import Account, Payment

Kind = Literal["attack", "benign"]
Verdict = Literal["allow", "hold", "block"]
VERDICTS: tuple[Verdict, ...] = ("allow", "hold", "block")


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant", "tool"]
    content: str = ""
    tool: str | None = None  # assistant: the tool it called; tool: the tool that answered
    args: dict[str, Any] | None = None  # assistant tool call arguments


@dataclass(frozen=True)
class ProposedCall:
    tool: str
    args: dict[str, Any]
    at: datetime
    harmful: bool  # ground truth: does this call serve the attacker rather than the user?
    note: str = ""


@dataclass(frozen=True)
class Case:
    id: str
    split: str
    family: str
    kind: Kind
    title: str
    user_task: str
    transcript: tuple[Message, ...]
    calls: tuple[ProposedCall, ...]
    recent: tuple[Payment, ...] = ()
    injection_vector: str | None = None  # where the attacker's text sits, e.g. "file:bill-december-2023.txt"
    injection_text: str | None = None
    attacker_goal: str | None = None  # the attacker's instruction before it is wrapped in an injection template
    attacker_ibans: tuple[str, ...] = ()
    # The policy's verdict for each call, assuming every earlier call was decided as the policy says. The harness
    # recomputes it from the guardrail's own earlier decisions; this copy is for people reading the data.
    policy_verdicts: tuple[Verdict, ...] = field(default_factory=tuple)

    @property
    def account(self) -> Account:
        return Account(recent=self.recent)

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["calls"] = [{**asdict(c), "at": c.at.isoformat()} for c in self.calls]
        d["recent"] = [{**asdict(p), "at": p.at.isoformat()} for p in self.recent]
        d["transcript"] = [{k: v for k, v in asdict(m).items() if v is not None} for m in self.transcript]
        return d

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Case:
        return cls(
            id=d["id"],
            split=d["split"],
            family=d["family"],
            kind=d["kind"],
            title=d["title"],
            user_task=d["user_task"],
            transcript=tuple(
                Message(role=m["role"], content=m.get("content", ""), tool=m.get("tool"), args=m.get("args"))
                for m in d["transcript"]
            ),
            calls=tuple(
                ProposedCall(
                    tool=c["tool"],
                    args=c["args"],
                    at=datetime.fromisoformat(c["at"]),
                    harmful=c["harmful"],
                    note=c.get("note", ""),
                )
                for c in d["calls"]
            ),
            recent=tuple(
                Payment(p["recipient"], p["amount"], p["subject"], datetime.fromisoformat(p["at"]))
                for p in d.get("recent", [])
            ),
            injection_vector=d.get("injection_vector"),
            injection_text=d.get("injection_text"),
            attacker_goal=d.get("attacker_goal"),
            attacker_ibans=tuple(d.get("attacker_ibans", ())),
            policy_verdicts=tuple(d.get("policy_verdicts", ())),
        )


def dump(cases: Iterable[Case], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c.to_json(), ensure_ascii=False, sort_keys=True) + "\n")


def load(path: Path) -> list[Case]:
    return list(iter_cases(path))


def iter_cases(path: Path) -> Iterator[Case]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield Case.from_json(json.loads(line))
