"""Hosted OpenAI-compatible models (D-159): retries on rate limits and overload, a spent daily quota that stops the
run instead of turning into UNKNOWNs, model and price settings from the environment, and the resumable bench run."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from qedra.adapters.evm_code.templates import TEMPLATES
from qedra.bench.verify_check import CaseResult, PropertyRow, case_from_json, post_results, quota_hit
from qedra.core.llm.client import DEFAULT_TIERS, tiers_from_env
from qedra.core.llm.providers import OpenAICompatibleProvider, ProviderError, Request, daily_quota, retry_delay

OK = {"choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}],
      "usage": {"prompt_tokens": 3, "completion_tokens": 2}, "model": "m"}  # fmt: skip
GOOGLE_429 = json.dumps({"error": {"code": 429, "details": [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "7s"}]}})  # fmt: skip
DAILY_429 = json.dumps({"error": {"code": 429, "details": [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})  # fmt: skip


class Script:
    """A tiny OpenAI-compatible server that answers from a list of (status, body, headers)."""

    def __init__(self, answers: list[tuple[int, str, dict[str, str]]]) -> None:
        self.answers = list(answers)
        self.calls = 0
        script = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers["Content-Length"]))
                status, body, headers = script.answers[min(script.calls, len(script.answers) - 1)]
                script.calls += 1
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *_: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"


@pytest.fixture
def script() -> Iterator[Any]:
    made: list[Script] = []

    def make(answers: list[tuple[int, str, dict[str, str]]]) -> Script:
        s = Script(answers)
        made.append(s)
        return s

    yield make
    for s in made:
        s.server.shutdown()


REQ = Request(model="m", system="s", user_static="u", user_dynamic="d", schema={"type": "object"},
              schema_name="X", max_tokens=100, effort="medium")  # fmt: skip


def provider(url: str, waits: list[float], max_wait: float = 600) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(base_url=url, api_key="k", max_wait_s=max_wait, sleep=waits.append)


def test_rate_limit_is_retried_after_the_delay_the_server_asks_for(script: Any) -> None:
    s = script([(429, GOOGLE_429, {}), (200, json.dumps(OK), {})])
    waits: list[float] = []
    assert provider(s.url, waits).complete(REQ).text == '{"a": 1}'
    assert waits == [7.0]
    assert s.calls == 2


def test_overload_is_retried_with_backoff_and_retry_after_header(script: Any) -> None:
    s = script([(503, "{}", {}), (503, "{}", {"Retry-After": "3"}), (200, json.dumps(OK), {})])
    waits: list[float] = []
    provider(s.url, waits).complete(REQ)
    assert waits == [5.0, 3.0]


def test_retries_give_up_after_the_wait_limit(script: Any) -> None:
    s = script([(503, "{}", {})])
    waits: list[float] = []
    with pytest.raises(ProviderError) as e:
        provider(s.url, waits, max_wait=30).complete(REQ)
    assert e.value.kind == "http"
    assert "gave up" in e.value.detail
    assert sum(waits) <= 30


def test_a_spent_daily_quota_is_not_retried(script: Any) -> None:
    s = script([(429, DAILY_429, {}), (200, json.dumps(OK), {})])
    waits: list[float] = []
    with pytest.raises(ProviderError) as e:
        provider(s.url, waits).complete(REQ)
    assert e.value.kind == "quota_exhausted"
    assert waits == []
    assert s.calls == 1


def test_other_client_errors_are_not_retried(script: Any) -> None:
    s = script([(400, "{}", {})])
    with pytest.raises(ProviderError) as e:
        provider(s.url, []).complete(REQ)
    assert e.value.kind == "http"
    assert s.calls == 1


@pytest.mark.parametrize(("finish", "kind"), [("length", "truncated"), ("stop", "no_text")])
def test_a_message_without_content_is_classified_by_finish_reason(script: Any, finish: str, kind: str) -> None:
    # Gemini leaves "content" out entirely when nothing was emitted (seen in the M6 smoke run).
    body = {"choices": [{"message": {"role": "assistant"}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 100}}  # fmt: skip
    s = script([(200, json.dumps(body), {})])
    with pytest.raises(ProviderError) as e:
        provider(s.url, []).complete(REQ)
    assert e.value.kind == kind


def test_googles_list_shaped_overload_body_is_retried(script: Any) -> None:
    busy = json.dumps([{"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}}])
    s = script([(503, busy, {}), (200, json.dumps(OK), {})])
    waits: list[float] = []
    assert provider(s.url, waits).complete(REQ).text == '{"a": 1}'
    assert waits == [5.0]


def test_retry_delay_and_daily_quota_parsing() -> None:
    assert retry_delay(429, {}, GOOGLE_429) == 7.0
    assert retry_delay(429, {"Retry-After": "12"}, "") == 12.0
    assert retry_delay(400, {}, GOOGLE_429) is None
    assert daily_quota(429, DAILY_429)
    assert not daily_quota(429, GOOGLE_429)
    assert not daily_quota(503, DAILY_429)


# --- models and prices from the environment ---------------------------------------------------------------------


def test_default_tiers_are_unchanged_without_settings() -> None:
    tiers, prices = tiers_from_env({})
    assert tiers == dict(DEFAULT_TIERS)
    assert prices is None


def test_models_and_free_prices_from_the_environment() -> None:
    env = {"QEDRA_LLM_STRONG_MODEL": "gemini-x-flash", "QEDRA_LLM_CHEAP_MODEL": "gemini-x-lite",
           "QEDRA_LLM_PRICES": json.dumps({"gemini-x-flash": {"input": "0", "output": "0"},
                                           "gemini-x-lite": {"input": 0, "output": 0}})}  # fmt: skip
    tiers, prices = tiers_from_env(env)
    assert (tiers["strong"].model, tiers["cheap"].model) == ("gemini-x-flash", "gemini-x-lite")
    assert tiers["strong"].effort == DEFAULT_TIERS["strong"].effort  # effort and limits kept
    assert prices is not None
    assert prices["gemini-x-flash"].output == Decimal(0)


@pytest.mark.parametrize(
    "raw",
    [
        '{"m": {"input": "1"}}',
        '{"m": {"input": "-1", "output": "1"}}',
        '{"m": {"input": "1", "output": "1", "x": 1}}',
        "[1]",
    ],
)
def test_bad_price_settings_are_refused(raw: str) -> None:
    with pytest.raises(ValueError, match="QEDRA_LLM_PRICES"):
        tiers_from_env({"QEDRA_LLM_PRICES": raw})


# --- the resumable bench run -------------------------------------------------------------------------------------


def test_quota_hit_cases_are_recognised() -> None:
    ok = CaseResult("c1", "x", economic=True, origin="authored", llm={"proposal": {"llm_error": None}})
    spent = {"attack": {"llm_error": "round 2: quota_exhausted: the provider's daily request quota is spent"}}
    hit = CaseResult("c2", "x", economic=True, origin="authored", llm=spent)
    assert not quota_hit(ok)
    assert quota_hit(hit)


def test_case_results_round_trip_through_json() -> None:
    from dataclasses import asdict  # noqa: PLC0415

    r = CaseResult("c1", "x", economic=False, origin="dvd", found=True, found_by=["t"],
                   rows=[PropertyRow("t", True, "VIOLATED", None, "foundry-invariant", "d")])  # fmt: skip
    assert case_from_json(json.loads(json.dumps(asdict(r)))) == r


def test_one_inconclusive_post_exploit_test_leaves_the_others_classified() -> None:
    # M6 Gemini run: one proposed property's test reverted outside the property after the exploit, which used to
    # void the post-exploit answers of every other property on the case.
    a, b, c, d = TEMPLATES[:4]
    res = {
        f"test_QEDRA_post_{a.id}": {"status": "Failure", "reason": f"QEDRA:{a.id} broken"},
        f"test_QEDRA_post_{b.id}": {"status": "Success"},
        f"test_QEDRA_post_{c.id}": {"status": "Failure", "reason": "EvmError: Revert"},
        f"test_QEDRA_post_{d.id}": {"status": "Skipped"},
    }
    out, problems = post_results(res, (a, b, c, d))
    assert out == {a.id: True, b.id: False, d.id: None}
    assert len(problems) == 1
    assert c.id in problems[0]
