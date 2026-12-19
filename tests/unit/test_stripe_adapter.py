"""Stripe Connect payout adapter: request shape and failure classification (no network, no Stripe account)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from qedra.adapters.payments.provider import (
    PayoutProvider,
    ProviderRejectedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransferRequest,
    TransferState,
)
from qedra.adapters.payments.stripe import LiveModeRefusedError, StripeProvider
from qedra.core.models.money import Money

Handler = Callable[[httpx.Request], httpx.Response]
ACCT = "acct_1TestAccount00"


def stripe(handler: Handler, **kw: Any) -> StripeProvider:
    client = httpx.Client(base_url="https://st.test", transport=httpx.MockTransport(handler))
    return StripeProvider(kw.pop("key", "sk_test_x"), client=client, **kw)


def transfer(ref: str = "pay-1", amount: int = 2500, currency: str = "usd", **extra: Any) -> dict[str, Any]:
    return {"id": "tr_123", "object": "transfer", "amount": amount, "currency": currency, "destination": ACCT,
            "transfer_group": ref, "metadata": {"qedra_reference": ref}, "livemode": False, "reversed": False,
            "amount_reversed": 0, **extra}  # fmt: skip


def req(ref: str = "pay-1", amount: str = "25.00", code: str = "USD") -> TransferRequest:
    return TransferRequest(ref, Money.of(amount, code), ACCT, "", "invoice 7")


def test_is_a_payout_provider() -> None:
    assert isinstance(stripe(lambda r: httpx.Response(200, json={})), PayoutProvider)


def test_live_key_refused_unless_live() -> None:
    with pytest.raises(LiveModeRefusedError):
        stripe(lambda r: httpx.Response(200), key="sk_live_abc")
    with pytest.raises(LiveModeRefusedError):
        stripe(lambda r: httpx.Response(200), key="rk_live_abc")
    assert stripe(lambda r: httpx.Response(200), key="sk_live_abc", live=True).live


def test_initiate_sends_form_and_idempotency_key() -> None:
    seen: list[httpx.Request] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json=transfer())

    rec = stripe(h).initiate_transfer(req())
    r = seen[0]
    assert (r.method, r.url.path) == ("POST", "/v1/transfers")
    assert r.headers["Idempotency-Key"] == "qedra-pay-1"
    assert r.headers["Authorization"] == "Bearer sk_test_x"
    form = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
    assert form == {"amount": "2500", "currency": "usd", "destination": ACCT, "transfer_group": "pay-1",
                    "metadata[qedra_reference]": "pay-1", "description": "invoice 7"}  # fmt: skip
    assert (rec.state, rec.provider_id, rec.duplicate) == (TransferState.SUCCEEDED, "tr_123", False)


def test_replayed_request_is_a_duplicate() -> None:
    p = stripe(lambda r: httpx.Response(200, json=transfer(), headers={"Idempotent-Replayed": "true"}))
    assert p.initiate_transfer(req()).duplicate


def test_zero_decimal_currency_sent_in_whole_units() -> None:
    seen: list[httpx.Request] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json=transfer(amount=500, currency="jpy"))

    stripe(h).initiate_transfer(req(amount="500", code="JPY"))
    assert parse_qs(seen[0].content.decode())["amount"] == ["500"]


@pytest.mark.parametrize(
    ("amount", "code", "why"),
    [("1.00", "USDC", "unsupported_currency"), ("1.005", "KWD", "invalid_amount"), ("0", "USD", "invalid_amount")],
)
def test_refused_before_any_request(amount: str, code: str, why: str) -> None:
    def h(r: httpx.Request) -> httpx.Response:
        raise AssertionError("must not reach Stripe")

    with pytest.raises(ProviderRejectedError) as e:
        stripe(h).initiate_transfer(req(amount=amount, code=code))
    assert e.value.code == why


def test_bad_account_and_reference_refused() -> None:
    p = stripe(lambda r: httpx.Response(200, json=transfer()))
    with pytest.raises(ProviderRejectedError):
        p.initiate_transfer(TransferRequest("pay-1", Money.of("1", "USD"), "0123456789", "057"))
    with pytest.raises(ProviderRejectedError):
        p.initiate_transfer(TransferRequest("pay 1/../x", Money.of("1", "USD"), ACCT, ""))


def test_card_error_is_rejected() -> None:
    body = {"error": {"type": "invalid_request_error", "code": "balance_insufficient", "message": "Insufficient"}}
    with pytest.raises(ProviderRejectedError) as e:
        stripe(lambda r: httpx.Response(400, json=body)).initiate_transfer(req())
    assert e.value.code == "balance_insufficient"


@pytest.mark.parametrize("status", [401, 403, 429])
def test_auth_and_rate_limits_are_unavailable(status: int) -> None:
    p = stripe(lambda r: httpx.Response(status, json={"error": {"message": "no"}}))
    with pytest.raises(ProviderUnavailableError) as e:
        p.initiate_transfer(req())
    assert not isinstance(e.value, ProviderTimeoutError)


@pytest.mark.parametrize("status", [500, 502, 409])
def test_server_errors_on_transfer_are_outcome_unknown(status: int) -> None:
    with pytest.raises(ProviderTimeoutError):
        stripe(lambda r: httpx.Response(status, json={"error": {}})).initiate_transfer(req())


def test_lost_answer_is_outcome_unknown_but_connect_failure_is_not() -> None:
    def lost(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=r)

    def down(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=r)

    with pytest.raises(ProviderTimeoutError):
        stripe(lost).initiate_transfer(req())
    with pytest.raises(ProviderUnavailableError) as e:
        stripe(down).initiate_transfer(req())
    assert not isinstance(e.value, ProviderTimeoutError)


def test_livemode_answer_refused_under_test_adapter() -> None:
    with pytest.raises(LiveModeRefusedError):
        stripe(lambda r: httpx.Response(200, json=transfer(livemode=True))).initiate_transfer(req())


@pytest.mark.parametrize("extra", [{"amount": 9999}, {"transfer_group": "other", "metadata": {}}, {"id": "x"}])
def test_mismatched_answer_is_outcome_unknown(extra: dict[str, Any]) -> None:
    with pytest.raises(ProviderTimeoutError):
        stripe(lambda r: httpx.Response(200, json=transfer(**extra))).initiate_transfer(req())


def test_status_found_reversed_and_partial() -> None:
    def make(t: dict[str, Any]) -> StripeProvider:
        return stripe(lambda r: httpx.Response(200, json={"object": "list", "data": [t], "livemode": False}))

    assert make(transfer()).transfer_status("pay-1").state is TransferState.SUCCEEDED
    full = make(transfer(reversed=True, amount_reversed=2500)).transfer_status("pay-1")
    assert (full.state, full.failure_code) == (TransferState.REVERSED, "reversed")
    part = make(transfer(amount_reversed=100)).transfer_status("pay-1")
    assert (part.state, part.failure_code) == (TransferState.REVERSED, "partial_reversal")


def test_status_queries_by_transfer_group() -> None:
    seen: list[httpx.Request] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json={"data": [transfer()]})

    stripe(h).transfer_status("pay-1")
    assert seen[0].url.path == "/v1/transfers"
    assert seen[0].url.params["transfer_group"] == "pay-1"


def test_status_none_or_many() -> None:
    with pytest.raises(ProviderRejectedError) as e:
        stripe(lambda r: httpx.Response(200, json={"data": []})).transfer_status("pay-1")
    assert e.value.code == "not_found"
    two = {"data": [transfer(), {**transfer(), "id": "tr_456"}]}
    with pytest.raises(ProviderUnavailableError):
        stripe(lambda r: httpx.Response(200, json=two)).transfer_status("pay-1")


def test_status_lookup_failure_is_unavailable_not_unknown() -> None:
    with pytest.raises(ProviderUnavailableError) as e:
        stripe(lambda r: httpx.Response(503, json={})).transfer_status("pay-1")
    assert not isinstance(e.value, ProviderTimeoutError)


def test_verify_beneficiary() -> None:
    acct = {"id": ACCT, "object": "account", "created": 1_700_000_000, "livemode": False,
            "capabilities": {"transfers": "active"}, "business_profile": {"name": "Ada Ltd"}}  # fmt: skip
    chk = stripe(lambda r: httpx.Response(200, json=acct)).verify_beneficiary(ACCT)
    assert (chk.exists, chk.account_name) == (True, "Ada Ltd")
    assert chk.registered_at is not None
    assert chk.registered_at.year == 2023
    inactive = {**acct, "capabilities": {"transfers": "pending"}}
    assert not stripe(lambda r: httpx.Response(200, json=inactive)).verify_beneficiary(ACCT).exists
    missing = {"error": {"type": "invalid_request_error", "code": "resource_missing"}}
    assert not stripe(lambda r: httpx.Response(404, json=missing)).verify_beneficiary(ACCT).exists
