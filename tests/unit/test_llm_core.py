"""LLM core (M6): budget never exceeded, exact costs, cache, schema handling, prompt freezing. No network, no spend."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel

from qedra.core.llm import prompts as prompts_mod
from qedra.core.llm.budget import Budget, BudgetExhausted
from qedra.core.llm.cache import ResponseCache
from qedra.core.llm.client import LLMClient, LLMError
from qedra.core.llm.pricing import PRICES, UnpricedModel, Usage, cost, price_for, upper_bound
from qedra.core.llm.prompts import PromptError, parse, strict_schema
from qedra.core.llm.providers import Completion, ProviderError, Request


class Out(BaseModel):
    answer: str
    n: int


class Scripted:
    """A provider that replays fixed completions; it records every request it was sent."""

    name = "scripted"

    def __init__(self, replies: list[Completion | ProviderError], prompt_tokens: int = 1000) -> None:
        self.replies = list(replies)
        self.sent: list[Request] = []
        self.prompt_tokens = prompt_tokens

    def count_prompt_tokens(self, req: Request) -> int:
        return self.prompt_tokens

    def complete(self, req: Request) -> Completion:
        self.sent.append(req)
        r = self.replies.pop(0)
        if isinstance(r, ProviderError):
            raise r
        return r


def ok(text: str, inp: int = 900, out: int = 400, model: str = "claude-opus-5-5") -> Completion:
    return Completion(text, Usage(inp, out), model, "end_turn")


@pytest.fixture
def prompt_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    body = "## system\nYou answer.\n\n## user-static\nSource: {{source}}\n\n## user\nQ: {{question}}\n"
    f = tmp_path / "demo.v1.md"
    f.write_text(body)
    (tmp_path / "MANIFEST.json").write_text(json.dumps({"demo": {"version": 1, "sha256": parse(f).sha256}}))
    monkeypatch.setattr(prompts_mod, "PROMPT_DIR", tmp_path)
    monkeypatch.setattr(prompts_mod, "MANIFEST", tmp_path / "MANIFEST.json")
    prompts_mod.load.cache_clear()
    yield tmp_path
    prompts_mod.load.cache_clear()


VALUES = {"source": "contract C {}", "question": "what?"}


def test_call_charges_exact_cost_and_validates(prompt_dir: Path) -> None:
    prov = Scripted([ok('{"answer": "x", "n": 3}', inp=1000, out=500)])
    c = LLMClient(prov, Budget(Decimal(2)))
    v = c.call("demo", VALUES, Out, "strong")
    assert v == Out(answer="x", n=3)
    # 1000 * $4/M + 500 * $20/M = 0.004 + 0.01
    assert c.ledger.cost_usd == Decimal("0.014")
    assert c.budget.spent == Decimal("0.014")
    req = prov.sent[0]
    assert req.user_static == "Source: contract C {}"
    assert req.user_dynamic == "Q: what?"
    assert req.schema["additionalProperties"] is False


def test_budget_refuses_a_call_that_might_not_fit(prompt_dir: Path) -> None:
    # Worst case of one strong call: 1000 prompt tokens * 4 * 1.25 + 16000 * 20 = $0.325
    prov = Scripted([ok('{"answer": "x", "n": 1}')])
    c = LLMClient(prov, Budget(Decimal("0.30")))
    with pytest.raises(LLMError) as e:
        c.call("demo", VALUES, Out, "strong")
    assert e.value.kind == "budget_exhausted"
    assert prov.sent == []  # never called
    assert c.ledger.calls[-1].outcome == "budget_exhausted"


@given(
    st.lists(st.tuples(st.integers(0, 50_000), st.integers(0, 16_000)), min_size=1, max_size=30),
    st.decimals(min_value=0, max_value=3, places=4),
)
def test_spend_never_exceeds_ceiling(calls: list[tuple[int, int]], ceiling: Decimal) -> None:
    price = price_for("claude-opus-5-5")
    b = Budget(ceiling)
    for inp, out in calls:
        bound = upper_bound(price, inp, 16_000)
        try:
            r = b.reserve(bound)
        except BudgetExhausted:
            continue
        b.settle(r, cost(price, Usage(inp, out)))
    assert b.spent <= ceiling
    assert not b.overrun


def test_overrun_stops_later_calls() -> None:
    b = Budget(Decimal(1))
    r = b.reserve(Decimal("0.1"))
    b.settle(r, Decimal("0.2"))  # billed above its bound
    assert b.overrun
    with pytest.raises(BudgetExhausted):
        b.reserve(Decimal("0.0001"))


def test_failed_call_without_usage_charges_the_bound(prompt_dir: Path) -> None:
    prov = Scripted([ProviderError("connection", "stream dropped")])
    c = LLMClient(prov, Budget(Decimal(2)))
    with pytest.raises(LLMError) as e:
        c.call("demo", VALUES, Out, "strong")
    assert e.value.kind == "provider_error"
    assert c.budget.spent == upper_bound(price_for("claude-opus-5-5"), 1000, 16_000)


def test_refusal_and_truncation_are_charged_and_reported(prompt_dir: Path) -> None:
    prov = Scripted(
        [ProviderError("refusal", "declined", Usage(500, 10)), ProviderError("truncated", "max", Usage(500, 16_000))]
    )
    c = LLMClient(prov, Budget(Decimal(2)))
    for kind in ("refusal", "truncated"):
        with pytest.raises(LLMError) as e:
            c.call("demo", VALUES, Out, "strong")
        assert e.value.kind == kind
    assert [x.outcome for x in c.ledger.calls] == ["refusal", "truncated"]
    assert c.ledger.cost_usd == cost(price_for("claude-opus-5-5"), Usage(500, 10)) + cost(
        price_for("claude-opus-5-5"), Usage(500, 16_000)
    )


def test_invalid_output_is_charged_not_cached(prompt_dir: Path, tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path / "c.sqlite")
    prov = Scripted([ok('{"answer": "x"}'), ok('{"answer": "y", "n": 2}')])
    c = LLMClient(prov, Budget(Decimal(2)), cache=cache)
    with pytest.raises(LLMError) as e:
        c.call("demo", VALUES, Out, "strong")
    assert e.value.kind == "invalid_output"
    assert c.call("demo", VALUES, Out, "strong").answer == "y"
    assert len(prov.sent) == 2


def test_cache_hit_costs_nothing_and_keys_on_inputs(prompt_dir: Path, tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path / "c.sqlite")
    prov = Scripted([ok('{"answer": "a", "n": 1}'), ok('{"answer": "b", "n": 2}'), ok('{"answer": "c", "n": 3}')])
    c = LLMClient(prov, Budget(Decimal(2)), cache=cache)
    first = c.call("demo", VALUES, Out, "strong")
    again = c.call("demo", VALUES, Out, "strong")
    assert first == again
    assert c.ledger.calls[1].outcome == "cache_hit"
    assert c.ledger.calls[1].cost_usd == 0
    assert c.ledger.calls[1].original_cost_usd == c.ledger.calls[0].cost_usd
    assert c.call("demo", {**VALUES, "question": "other"}, Out, "strong").answer == "b"
    assert c.call("demo", VALUES, Out, "cheap").answer == "c"  # another model is another key
    assert len(prov.sent) == 3


def test_unpriced_model_is_refused() -> None:
    from qedra.core.llm.client import TierConfig  # noqa: PLC0415

    with pytest.raises(UnpricedModel):
        LLMClient(Scripted([]), Budget(Decimal(1)), tiers={"strong": TierConfig("mystery-1", "high", 100)})


def test_unknown_serving_model_charges_the_bound(prompt_dir: Path) -> None:
    prov = Scripted([ok('{"answer": "x", "n": 1}', model="some-other-model")])
    c = LLMClient(prov, Budget(Decimal(2)))
    c.call("demo", VALUES, Out, "strong")
    assert c.budget.spent == upper_bound(price_for("claude-opus-5-5"), 1000, 16_000)


def test_haiku_long_prompt_tier() -> None:
    p = PRICES["claude-haiku-5-5"]
    assert cost(p, Usage(100_000, 0)) == Decimal("0.01")
    assert cost(p, Usage(100_001, 0)) == Decimal("100001") * Decimal("0.50") / Decimal(1_000_000)


def test_prompt_rendering_rejects_missing_and_unused(prompt_dir: Path) -> None:
    p = prompts_mod.load("demo")
    with pytest.raises(PromptError):
        p.render({"source": "x"})
    with pytest.raises(PromptError):
        p.render({**VALUES, "extra": "y"})


def test_changed_prompt_without_version_bump_is_refused(prompt_dir: Path) -> None:
    (prompt_dir / "demo.v1.md").write_text("## system\nchanged\n\n## user\n{{question}}\n")
    with pytest.raises(PromptError, match="bump its version"):
        prompts_mod.load("demo")


class Inner(BaseModel):
    k: str
    opt: int | None = None


class Outer(BaseModel):
    items: list[Inner]
    tag: str = "x"


def test_strict_schema_closes_objects_and_inlines_refs() -> None:
    s = strict_schema(Outer)
    assert s["additionalProperties"] is False
    assert s["required"] == ["items", "tag"]
    inner = s["properties"]["items"]["items"]
    assert inner["additionalProperties"] is False
    assert inner["required"] == ["k", "opt"]
    assert "$defs" not in json.dumps(s)
    assert "$ref" not in json.dumps(s)
    assert "default" not in json.dumps(s)
