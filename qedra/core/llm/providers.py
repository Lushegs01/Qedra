"""LLM providers (spec section 3): Anthropic by default, an OpenAI-compatible endpoint for local models (Rule 10).

A provider turns one request into one schema-constrained JSON completion plus exact token usage. It knows nothing
about budgets, caches or prompts; :mod:`qedra.core.llm.client` does. Nothing here logs request or response bodies:
they carry customer code.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

from qedra.core.llm.pricing import Usage

if TYPE_CHECKING:
    from anthropic.types import MessageParam, TextBlockParam

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class ProviderError(RuntimeError):
    """The provider failed or answered with something other than a complete completion."""

    def __init__(self, kind: str, detail: str, usage: Usage | None = None) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind  # refusal | truncated | no_text | http | connection | config | quota_exhausted
        self.detail = detail
        self.usage = usage  # tokens billed even though the call failed


@dataclass(frozen=True)
class Request:
    model: str
    system: str
    user_static: str  # stable prefix of the user turn (sources); cached across calls where the provider can
    user_dynamic: str  # the varying tail (feedback, the question)
    schema: dict[str, Any]
    schema_name: str
    max_tokens: int
    effort: Effort


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage
    model: str  # the model that served the call
    stop_reason: str


class Provider(Protocol):
    name: str

    def count_prompt_tokens(self, req: Request) -> int:
        """An upper bound on the prompt tokens ``req`` will be billed for."""
        ...

    def complete(self, req: Request) -> Completion: ...


def bytes_bound(req: Request) -> int:
    """No tokenizer produces more tokens than UTF-8 bytes; the margin covers the provider's own framing."""
    raw = req.system + req.user_static + req.user_dynamic + json.dumps(req.schema)
    return len(raw.encode()) + 2048


class AnthropicProvider:
    """Claude through the official SDK. Credentials come from the environment (Rule 10), never from arguments.

    Refusals are not retried on another model (D-095): a refusal is reported as one, and the work it was for is
    UNKNOWN. The source block is marked cacheable so attack-search rounds over the same contract reuse it.
    """

    name = "anthropic"

    def __init__(self, timeout_s: float = 600.0) -> None:
        import anthropic  # noqa: PLC0415 - optional at import time: Guard's decision path never loads this module

        self._anthropic = anthropic
        self._client = anthropic.Anthropic(timeout=timeout_s, max_retries=2)

    def _messages(self, req: Request) -> list[MessageParam]:
        blocks: list[TextBlockParam] = []
        if req.user_static:
            blocks.append({"type": "text", "text": req.user_static, "cache_control": {"type": "ephemeral"}})
        blocks.append({"type": "text", "text": req.user_dynamic or "(no further input)"})
        return [{"role": "user", "content": blocks}]

    def count_prompt_tokens(self, req: Request) -> int:
        try:
            r = self._client.messages.count_tokens(
                model=req.model,
                system=req.system,
                messages=self._messages(req),
            )
        except self._anthropic.APIError:
            return bytes_bound(req)
        # Structured outputs add the schema to the prompt; count it as bytes, which can only over-state.
        return int(r.input_tokens) + len(json.dumps(req.schema).encode()) + 1024

    def complete(self, req: Request) -> Completion:
        a = self._anthropic
        try:
            with self._client.messages.stream(
                model=req.model,
                max_tokens=req.max_tokens,
                system=req.system,
                messages=self._messages(req),
                output_config={"effort": req.effort, "format": {"type": "json_schema", "schema": req.schema}},
            ) as stream:
                msg = stream.get_final_message()
        except a.AuthenticationError as e:
            raise ProviderError("config", f"Anthropic API rejected the credential ({e.status_code})") from e
        except a.BadRequestError as e:
            raise ProviderError("http", f"bad request: {e.message}") from e
        except a.APIStatusError as e:
            raise ProviderError("http", f"HTTP {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise ProviderError("connection", str(e)) from e
        u = msg.usage
        usage = Usage(
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_read_tokens=u.cache_read_input_tokens or 0,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
        )
        stop = str(msg.stop_reason)
        if stop == "refusal":
            cat = getattr(msg.stop_details, "category", None) if msg.stop_details else None
            raise ProviderError("refusal", f"model declined (category={cat})", usage)
        if stop == "max_tokens":
            raise ProviderError("truncated", f"hit max_tokens={req.max_tokens}", usage)
        text = "".join(b.text for b in msg.content if b.type == "text")
        if not text:
            raise ProviderError("no_text", f"no text block (stop_reason={stop})", usage)
        return Completion(text=text, usage=usage, model=msg.model, stop_reason=stop)


RETRYABLE = frozenset({429, 500, 502, 503, 504})


def retry_delay(status: int, headers: Any, body: str) -> float | None:
    """Seconds the server asks us to wait, from ``Retry-After`` or a Google ``RetryInfo.retryDelay`` ("37s")."""
    ra = headers.get("Retry-After") if headers is not None else None
    if ra:
        try:
            return max(0.0, float(ra))
        except ValueError:
            pass
    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
    return float(m.group(1)) if status in RETRYABLE and m else None


def daily_quota(status: int, body: str) -> bool:
    """A per-day quota is spent: waiting minutes will not help, so the caller must stop and resume after the reset."""
    return status == 429 and bool(re.search(r"PerDay|per_day|requests per day", body, re.IGNORECASE))


class OpenAICompatibleProvider:
    """A local or self-hosted model behind an OpenAI-compatible ``/chat/completions`` endpoint (Rule 10).

    Configure with ``QEDRA_LLM_BASE_URL`` (and ``QEDRA_LLM_API_KEY`` if the server wants one). Its prices are whatever
    the operator configures (often zero); token counts are bounded by bytes because no tokenizer is available here.
    """

    name = "openai_compatible"

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_s: float = 600.0,
        max_wait_s: float | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        url = base_url or os.environ.get("QEDRA_LLM_BASE_URL")
        if not url:
            raise ProviderError("config", "QEDRA_LLM_BASE_URL is not set")
        self._url = url.rstrip("/") + "/chat/completions"
        self._key = api_key or os.environ.get("QEDRA_LLM_API_KEY")
        self._timeout = timeout_s
        # Rate limits and overload (429, 5xx) are retried with backoff for up to this long per call: a hosted free
        # tier answers 429 or 503 often, and each failure would otherwise become an UNKNOWN that measures the quota.
        self._max_wait = max_wait_s if max_wait_s is not None else float(os.environ.get("QEDRA_LLM_MAX_WAIT_S", "600"))
        self._sleep = sleep

    def _post(self, payload: bytes, headers: dict[str, str]) -> dict[str, Any]:
        waited, backoff = 0.0, 5.0
        while True:
            http_req = urllib.request.Request(self._url, payload, headers, method="POST")  # noqa: S310
            try:
                with urllib.request.urlopen(http_req, timeout=self._timeout) as resp:  # noqa: S310 - operator-set URL
                    return dict(json.loads(resp.read()))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:20_000]
                if daily_quota(e.code, body):
                    raise ProviderError("quota_exhausted", "the provider's daily request quota is spent") from e
                if e.code not in RETRYABLE:
                    raise ProviderError("http", f"HTTP {e.code}") from e
                delay = retry_delay(e.code, e.headers, body)
                why = f"HTTP {e.code}"
            except (urllib.error.URLError, TimeoutError) as e:
                delay, why = None, f"connection: {e}"
            wait = min(delay if delay is not None else backoff, 120.0)
            if waited + wait > self._max_wait:
                raise ProviderError(
                    "http" if why.startswith("HTTP") else "connection",
                    f"{why} (gave up after {waited:.0f}s of retries)",
                )
            self._sleep(wait)
            waited += wait
            backoff = min(backoff * 2, 120.0)

    def count_prompt_tokens(self, req: Request) -> int:
        return bytes_bound(req)

    def complete(self, req: Request) -> Completion:
        body = {
            "model": req.model,
            "max_tokens": req.max_tokens,
            "messages": [
                {"role": "system", "content": req.system},
                {"role": "user", "content": req.user_static + "\n\n" + req.user_dynamic},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": req.schema_name, "schema": req.schema, "strict": True},
            },
        }
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        data = self._post(json.dumps(body).encode(), headers)
        try:
            choice = data["choices"][0]
            u = data.get("usage") or {}
            usage = Usage(int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)))
            finish = str(choice.get("finish_reason"))
            # Gemini omits "content" entirely when nothing was emitted (e.g. thinking used up
            # max_tokens); fall through so finish_reason decides the error kind.
            text = choice["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise ProviderError("no_text", f"unexpected response shape: {e}") from e
        if finish == "length":
            raise ProviderError("truncated", f"hit max_tokens={req.max_tokens}", usage)
        if not text:
            raise ProviderError("no_text", f"empty content (finish_reason={finish})", usage)
        return Completion(text=text, usage=usage, model=str(data.get("model", req.model)), stop_reason=finish)
