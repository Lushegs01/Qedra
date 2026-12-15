"""The LLM proposer's one entry point (spec 5.5): versioned prompt in, schema-validated hypothesis out.

Every call goes through the same steps: render the frozen prompt, look in the cache, reserve the call's worst-case
cost against the run's budget, call the provider, settle the actual cost, then validate the JSON against the output
model. Nothing returned here is a verdict; callers must check it with a deterministic tool before reporting anything.

Model tiering (Rule 13): ``strong`` (default Claude Opus 5.5) proposes properties and attacks; ``cheap`` (default
Claude Haiku 5.5) does triage and first repair attempts, and a repair escalates to ``strong`` after one failure
(:data:`REPAIR_LADDER`).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ValidationError

from qedra.core.llm.budget import Budget, BudgetExhausted
from qedra.core.llm.cache import ResponseCache, cache_key
from qedra.core.llm.pricing import Price, Usage, cost, price_for, upper_bound
from qedra.core.llm.prompts import load, strict_schema
from qedra.core.llm.providers import Effort, Provider, ProviderError, Request

Tier = Literal["cheap", "strong"]
REPAIR_LADDER: tuple[Tier, ...] = ("cheap", "strong")


@dataclass(frozen=True)
class TierConfig:
    model: str
    effort: Effort
    max_tokens: int


DEFAULT_TIERS: Mapping[Tier, TierConfig] = {
    "strong": TierConfig("claude-opus-5-5", "high", 16_000),
    "cheap": TierConfig("claude-haiku-5-5", "medium", 8_000),
}


class LLMError(RuntimeError):
    """A call produced no usable hypothesis. ``kind`` says why; budget_exhausted maps to UNKNOWN(budget_exhausted)."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class CallRecord:
    prompt: str  # id.vN
    prompt_sha256: str
    tier: Tier
    model: str
    outcome: str  # ok | cache_hit | refusal | truncated | invalid_output | provider_error | budget_exhausted
    cost_usd: Decimal  # charged to this run
    usage: Usage | None
    seconds: float
    original_cost_usd: Decimal | None = None  # for cache hits: what the stored call cost when it was made


@dataclass
class Ledger:
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def cost_usd(self) -> Decimal:
        return sum((c.cost_usd for c in self.calls), Decimal(0))

    def summary(self) -> dict[str, object]:
        by: dict[str, int] = {}
        for c in self.calls:
            by[c.outcome] = by.get(c.outcome, 0) + 1
        return {"calls": len(self.calls), "cost_usd": str(self.cost_usd), "outcomes": by}


class LLMClient:
    def __init__(
        self,
        provider: Provider,
        budget: Budget,
        *,
        tiers: Mapping[Tier, TierConfig] = DEFAULT_TIERS,
        cache: ResponseCache | None = None,
        prices: dict[str, Price] | None = None,
    ) -> None:
        self.provider = provider
        self.budget = budget
        self.tiers = dict(tiers)
        self.cache = cache
        self.prices = prices
        self.ledger = Ledger()
        for t in self.tiers.values():
            price_for(t.model, prices)  # refuse unpriced models up front (D-093)

    def _record(self, rec: CallRecord) -> None:
        self.ledger.calls.append(rec)

    def call[T: BaseModel](self, prompt_id: str, values: dict[str, str], out: type[T], tier: Tier) -> T:
        prompt = load(prompt_id)
        cfg = self.tiers[tier]
        system, static, dynamic = prompt.render(values)
        req = Request(
            model=cfg.model,
            system=system,
            user_static=static,
            user_dynamic=dynamic,
            schema=strict_schema(out),
            schema_name=out.__name__,
            max_tokens=cfg.max_tokens,
            effort=cfg.effort,
        )
        name = f"{prompt.id}.v{prompt.version}"
        key = cache_key(prompt.id, prompt.version, req)
        t0 = time.monotonic()

        def rec(outcome: str, charged: Decimal, usage: Usage | None, original: Decimal | None = None) -> None:
            self._record(
                CallRecord(
                    name, prompt.sha256, tier, cfg.model, outcome, charged, usage, time.monotonic() - t0, original
                )
            )

        if self.cache is not None and (hit := self.cache.get(key)) is not None:
            _, text, usage, original = hit
            try:
                value = out.model_validate_json(text)
            except ValidationError:
                pass  # a stale entry for a changed output model: ignore it and call again
            else:
                rec("cache_hit", Decimal(0), usage, original)
                return value

        price = price_for(cfg.model, self.prices)
        bound = upper_bound(price, self.provider.count_prompt_tokens(req), cfg.max_tokens)
        try:
            reserved = self.budget.reserve(bound)
        except BudgetExhausted as e:
            rec("budget_exhausted", Decimal(0), None)
            raise LLMError("budget_exhausted", str(e)) from e
        try:
            completion = self.provider.complete(req)
        except ProviderError as e:
            # Usage unknown (e.g. a dropped stream): charge the reserved bound, which can only over-state (D-093).
            charged = cost(price, e.usage) if e.usage is not None else reserved
            self.budget.settle(reserved, charged)
            kind = e.kind if e.kind in {"refusal", "truncated", "quota_exhausted"} else "provider_error"
            rec(kind, charged, e.usage)
            raise LLMError(kind, e.detail) from e
        if completion.model == cfg.model:
            charged = cost(price, completion.usage)
        elif completion.model in self._known():
            charged = cost(price_for(completion.model, self.prices), completion.usage)
        else:  # served by a model we cannot price: charge the bound, which can only over-state
            charged = reserved
        self.budget.settle(reserved, charged)
        try:
            json.loads(completion.text)
            value = out.model_validate_json(completion.text)
        except (ValueError, ValidationError) as e:
            rec("invalid_output", charged, completion.usage)
            raise LLMError("invalid_output", str(e)[:2000]) from e
        if self.cache is not None:
            self.cache.put(
                key, name, model=completion.model, text=completion.text, usage=completion.usage, cost=charged
            )
        rec("ok", charged, completion.usage)
        return value

    def _known(self) -> set[str]:
        from qedra.core.llm.pricing import PRICES  # noqa: PLC0415

        return set(PRICES) | set(self.prices or {})


def client_from_env(budget_usd: Decimal, *, provider: str | None = None, use_cache: bool = True) -> LLMClient:
    """A client configured from the environment (Rule 10): ``QEDRA_LLM_PROVIDER`` is ``anthropic`` (default) or
    ``openai-compatible`` (``QEDRA_LLM_BASE_URL``; a model missing from the price table is refused, D-093).
    Keys are read by the provider from the environment, never passed around."""
    from qedra.core.llm.providers import AnthropicProvider, OpenAICompatibleProvider  # noqa: PLC0415

    kind = provider or os.environ.get("QEDRA_LLM_PROVIDER", "anthropic")
    prov: Provider
    if kind == "anthropic":
        prov = AnthropicProvider()
    elif kind == "openai-compatible":
        prov = OpenAICompatibleProvider()
    else:
        raise ValueError(f"unknown QEDRA_LLM_PROVIDER {kind!r}")
    tiers, prices = tiers_from_env(os.environ)
    return LLMClient(prov, Budget(budget_usd), tiers=tiers, prices=prices, cache=ResponseCache() if use_cache else None)


def tiers_from_env(env: Mapping[str, str]) -> tuple[dict[Tier, TierConfig], dict[str, Price] | None]:
    """``QEDRA_LLM_STRONG_MODEL`` / ``QEDRA_LLM_CHEAP_MODEL`` replace the default models (keeping each tier's effort
    and output limit). ``QEDRA_LLM_PRICES`` is JSON ``{"model": {"input": "0.30", "output": "2.50"}}`` in USD per
    million tokens, for models the built-in table does not know: a free tier is priced at "0" explicitly, never by
    default, so a paid key is never mistaken for a free one (D-093, D-159)."""
    tiers: dict[Tier, TierConfig] = dict(DEFAULT_TIERS)
    for tier, var in (("strong", "QEDRA_LLM_STRONG_MODEL"), ("cheap", "QEDRA_LLM_CHEAP_MODEL")):
        model = env.get(var, "").strip()
        if model:
            t: Tier = "strong" if tier == "strong" else "cheap"
            tiers[t] = TierConfig(model, tiers[t].effort, tiers[t].max_tokens)
    raw = env.get("QEDRA_LLM_PRICES", "").strip()
    if not raw:
        return tiers, None
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("QEDRA_LLM_PRICES must be a JSON object")
    prices: dict[str, Price] = {}
    for model, p in doc.items():
        if not isinstance(p, dict) or set(p) - {"input", "output", "cache_read"} or not {"input", "output"} <= set(p):
            raise ValueError(f"QEDRA_LLM_PRICES[{model!r}] needs input and output (and optionally cache_read)")
        inp, out = Decimal(str(p["input"])), Decimal(str(p["output"]))
        read = Decimal(str(p.get("cache_read", p["input"])))
        if min(inp, out, read) < 0:
            raise ValueError(f"QEDRA_LLM_PRICES[{model!r}]: prices cannot be negative")
        prices[model] = Price(input=inp, output=out, cache_read=read, cache_write=inp * Decimal("1.25"))
    return tiers, prices
