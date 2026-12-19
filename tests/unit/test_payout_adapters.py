"""M10 Paystack and Flutterwave adapters: request shape and failure classification (no network).

Real sandbox behaviour is exercised in tests/sandbox/ (needs the test keys); these tests pin down what the adapters do
with each kind of answer, because that decides whether Guard may report a payout as failed or must re-check it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from qedra.adapters.payments.flutterwave import FlutterwaveProvider, LiveKeyRefusedError
from qedra.adapters.payments.paystack import LiveModeRefusedError, PaystackProvider
from qedra.adapters.payments.provider import (
    PayoutProvider,
    ProviderRejectedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransferRequest,
    TransferState,
)
from qedra.core.models.money import Money

Handler = Callable[[httpx.Request], httpx.Response]


def paystack(handler: Handler, **kw: Any) -> PaystackProvider:
    return PaystackProvider(
        "sk_test_x", client=httpx.Client(base_url="https://ps.test", transport=httpx.MockTransport(handler)), **kw
    )


def flutterwave(handler: Handler) -> FlutterwaveProvider:
    return FlutterwaveProvider(
        "FLWSECK_TEST-x", client=httpx.Client(base_url="https://fw.test", transport=httpx.MockTransport(handler))
    )


def req(ref: str = "ref-0001", naira: str = "100") -> TransferRequest:
    return TransferRequest(ref, Money.of(naira, "NGN"), "0123456789", "001", "invoice 1")


INSUFFICIENT = {"status": False, "message": "Insufficient balance", "code": "insufficient_balance"}
RECIPIENT_DATA = {"recipient_code": "RCP_abc", "domain": "test"}
RECIPIENT = {
    "status": True,
    "message": "Transfer recipient created",
    "data": RECIPIENT_DATA,
}


def ps_transfer(
    status: str = "pending", amount: int = 10_000, domain: str = "test", ref: str = "ref-0001"
) -> dict[str, Any]:
    return {"status": True, "message": "Transfer has been queued",
            "data": {"reference": ref, "amount": amount, "currency": "NGN", "status": status, "domain": domain,
                     "transfer_code": "TRF_1"}}  # fmt: skip


def test_both_adapters_implement_the_payout_interface() -> None:
    assert isinstance(paystack(lambda r: httpx.Response(200)), PayoutProvider)
    assert isinstance(flutterwave(lambda r: httpx.Response(200)), PayoutProvider)


def test_live_keys_are_refused_unless_live_is_explicit() -> None:
    with pytest.raises(LiveModeRefusedError):
        PaystackProvider("sk_live_abc")
    with pytest.raises(LiveKeyRefusedError):
        FlutterwaveProvider("FLWSECK-abc-X")
    with pytest.raises(ValueError, match="not set"):
        PaystackProvider("")


def test_paystack_sends_kobo_to_a_recipient_and_maps_the_answer() -> None:
    seen: list[httpx.Request] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json=RECIPIENT if r.url.path == "/transferrecipient" else ps_transfer())

    rec = paystack(h).initiate_transfer(req())
    assert (rec.state, rec.amount, rec.provider_id) == (TransferState.PENDING, Money.of("100", "NGN"), "TRF_1")
    body = json.loads(seen[-1].content)
    assert body == {"source": "balance", "amount": 10_000, "currency": "NGN", "recipient": "RCP_abc",
                    "reference": "ref-0001", "reason": "invoice 1"}  # fmt: skip
    assert seen[-1].headers["authorization"] == "Bearer sk_test_x"


@pytest.mark.parametrize(("status", "state"), [("success", TransferState.SUCCEEDED), ("failed", TransferState.FAILED),
                                               ("reversed", TransferState.REVERSED), ("otp", TransferState.PENDING),
                                               ("something_new", TransferState.PENDING)])  # fmt: skip
def test_paystack_states_and_unknown_statuses_stay_pending(status: str, state: TransferState) -> None:
    rec = paystack(lambda r: httpx.Response(200, json=ps_transfer(status))).transfer_status("ref-0001")
    assert rec.state is state


def test_paystack_live_answer_is_refused_before_any_transfer() -> None:
    calls: list[str] = []

    def h(r: httpx.Request) -> httpx.Response:
        calls.append(r.url.path)
        return httpx.Response(200, json={**RECIPIENT, "data": {**RECIPIENT_DATA, "domain": "live"}})

    with pytest.raises(LiveModeRefusedError):
        paystack(h).initiate_transfer(req())
    assert calls == ["/transferrecipient"]  # never reached POST /transfer


def test_paystack_reference_rules_are_checked_before_sending() -> None:
    p = paystack(lambda r: pytest.fail("must not call Paystack"))
    for bad in ("Upper-Case", "has space", "x" * 101, ""):
        with pytest.raises(ProviderRejectedError, match="invalid_reference"):
            p.initiate_transfer(req(bad))
    with pytest.raises(ProviderRejectedError, match="unsupported_currency"):
        p.initiate_transfer(TransferRequest("ref-1", Money.of("1", "USD"), "0123456789", "001"))


def _transfer_handler(failure: Callable[[], httpx.Response]) -> Handler:
    def h(r: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=RECIPIENT) if r.url.path == "/transferrecipient" else failure()

    return h


def _raise(exc: type[Exception]) -> Callable[[], httpx.Response]:
    def f() -> httpx.Response:
        raise exc("boom")

    return f


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (_raise(httpx.ConnectError), ProviderUnavailableError),  # never reached Paystack
        (_raise(httpx.ReadTimeout), ProviderTimeoutError),  # sent; outcome unknown
        (_raise(httpx.RemoteProtocolError), ProviderTimeoutError),
        (lambda: httpx.Response(502, text="bad gateway"), ProviderTimeoutError),
        (lambda: httpx.Response(200, text="<html>"), ProviderTimeoutError),
        (lambda: httpx.Response(401, json={"status": False, "message": "Invalid key"}), ProviderUnavailableError),
        (lambda: httpx.Response(400, json=INSUFFICIENT), ProviderRejectedError),
        (lambda: httpx.Response(200, json=ps_transfer(amount=10_001)), ProviderTimeoutError),  # not what we sent
        (lambda: httpx.Response(200, json=ps_transfer(ref="other")), ProviderTimeoutError),
    ],
)  # fmt: skip
def test_paystack_transfer_failures_are_classified_fail_closed(
    failure: Callable[[], httpx.Response], error: type[Exception]
) -> None:
    with pytest.raises(error):
        paystack(_transfer_handler(failure)).initiate_transfer(req())


def test_paystack_read_failures_are_unavailable_not_unknown() -> None:
    with pytest.raises(ProviderUnavailableError):
        paystack(lambda r: httpx.Response(503, text="")).transfer_status("ref-0001")
    with pytest.raises(ProviderUnavailableError):
        paystack(_raise_handler(httpx.ReadTimeout)).transfer_status("ref-0001")


def _raise_handler(exc: type[Exception]) -> Handler:
    def h(r: httpx.Request) -> httpx.Response:
        raise exc("boom")

    return h


def test_paystack_unresolvable_beneficiary_does_not_exist() -> None:
    answer = {"status": False, "message": "Could not resolve account name.", "type": "validation_error"}
    check = paystack(lambda r: httpx.Response(422, json=answer)).verify_beneficiary("0123456789", "058")
    assert not check.exists


# ---- Flutterwave -------------------------------------------------------------------------------------------------


def fw_transfer(status: str = "NEW", amount: float = 100, ref: str = "ref-0001") -> dict[str, Any]:
    return {"status": "success", "message": "Transfer Queued Successfully",
            "data": {"id": 26251, "reference": ref, "amount": amount, "currency": "NGN", "status": status,
                     "complete_message": ""}}  # fmt: skip


def test_flutterwave_sends_whole_naira_and_maps_the_answer() -> None:
    seen: list[httpx.Request] = []

    def h(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(200, json=fw_transfer())

    rec = flutterwave(h).initiate_transfer(
        TransferRequest("ref-0001", Money.of("100", "NGN"), "0690000031", "044", "n")
    )
    assert (rec.state, rec.amount, rec.provider_id) == (TransferState.PENDING, Money.of("100", "NGN"), "26251")
    assert json.loads(seen[0].content) == {"account_bank": "044", "account_number": "0690000031", "amount": 100,
                                           "currency": "NGN", "debit_currency": "NGN", "reference": "ref-0001",
                                           "narration": "n"}  # fmt: skip


def test_flutterwave_refuses_kobo_rather_than_rounding() -> None:
    p = flutterwave(lambda r: pytest.fail("must not call Flutterwave"))
    with pytest.raises(ProviderRejectedError, match="whole naira"):
        p.initiate_transfer(TransferRequest("ref-0001", Money.of("100.50", "NGN"), "0690000031", "044"))


def test_flutterwave_status_by_reference_and_ambiguity() -> None:
    one = {"status": "success", "data": [fw_transfer("SUCCESSFUL")["data"]]}
    assert (
        flutterwave(lambda r: httpx.Response(200, json=one)).transfer_status("ref-0001").state
        is TransferState.SUCCEEDED
    )
    two = {"status": "success", "data": [fw_transfer()["data"], fw_transfer()["data"]]}
    with pytest.raises(ProviderUnavailableError, match="share reference"):
        flutterwave(lambda r: httpx.Response(200, json=two)).transfer_status("ref-0001")
    none = {"status": "success", "data": []}
    with pytest.raises(ProviderRejectedError, match="not_found"):
        flutterwave(lambda r: httpx.Response(200, json=none)).transfer_status("ref-0001")


def test_flutterwave_error_answers() -> None:
    whitelist = {"status": "error", "message": "Please enable IP Whitelisting to access this service", "data": None}
    with pytest.raises(ProviderRejectedError, match="IP Whitelisting"):
        flutterwave(lambda r: httpx.Response(400, json=whitelist)).initiate_transfer(
            TransferRequest("ref-0001", Money.of("100", "NGN"), "0690000031", "044"))  # fmt: skip
    with pytest.raises(ProviderTimeoutError):
        flutterwave(lambda r: httpx.Response(200, json=fw_transfer(amount=10_000))).initiate_transfer(
            TransferRequest("ref-0001", Money.of("100", "NGN"), "0690000031", "044"))  # fmt: skip


def test_paystack_existing_recipient_is_checked_then_used_without_creating_one() -> None:
    seen: list[tuple[str, str]] = []
    rcp = {"status": True, "data": {"recipient_code": "RCP_card123", "domain": "test", "active": True,
                                    "currency": "NGN", "type": "authorization"}}  # fmt: skip

    def h(r: httpx.Request) -> httpx.Response:
        seen.append((r.method, r.url.path))
        return httpx.Response(200, json=rcp if r.method == "GET" else ps_transfer())

    p = paystack(h)
    p.use_recipient("0123456789", "001", "RCP_card123")
    p.initiate_transfer(req())
    assert seen == [("GET", "/transferrecipient/RCP_card123"), ("POST", "/transfer")]


@pytest.mark.parametrize(
    "data",
    [
        {"recipient_code": "RCP_card123", "domain": "live", "active": True},  # a live recipient under a test adapter
        {"recipient_code": "RCP_card123", "domain": "test", "active": False},
        {"recipient_code": "RCP_other99", "domain": "test", "active": True},
        {"recipient_code": "RCP_card123", "domain": "test", "active": True, "currency": "GHS"},
    ],
)
def test_paystack_unusable_recipient_is_not_registered(data: dict[str, Any]) -> None:
    calls: list[str] = []

    def h(r: httpx.Request) -> httpx.Response:
        calls.append(r.method)
        return httpx.Response(200, json={"status": True, "data": data} if r.method == "GET" else RECIPIENT)

    p = paystack(h)
    with pytest.raises((ProviderRejectedError, LiveModeRefusedError)):
        p.use_recipient("0123456789", "001", "RCP_card123")
    with pytest.raises(ProviderRejectedError):
        p.use_recipient("0123456789", "001", "not-a-code")
    assert calls == ["GET"], "a bad code is refused before any request"
