"""M7 mock bank and generic payout interface (spec 8.3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from qedra.adapters.payments.mock_bank import Fault, MockBank
from qedra.adapters.payments.provider import (
    PayoutProvider,
    ProviderRejectedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransferRequest,
    TransferState,
)
from qedra.core.models.money import Money

T0 = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def bank(**kw: object) -> MockBank:
    b = MockBank(balances={"NGN": Money.of("1000000", "NGN")}, clock=lambda: T0, **kw)  # type: ignore[arg-type]
    b.register_beneficiary("0123456789", "044", "Ada Obi", at=T0 - timedelta(days=30))
    return b


def req(ref: str = "r1", naira: str = "1000", acct: str = "0123456789") -> TransferRequest:
    return TransferRequest(ref, Money.of(naira, "NGN"), acct, "044")


def test_it_is_a_payout_provider() -> None:
    assert isinstance(bank(), PayoutProvider)


def test_transfer_debits_settles_and_sends_one_webhook() -> None:
    b = bank()
    r = b.initiate_transfer(req())
    assert r.state is TransferState.PENDING
    assert b.balances["NGN"] == Money.of("999000", "NGN")
    (s,) = b.settle()
    assert s.state is TransferState.SUCCEEDED
    assert b.transfer_status("r1").state is TransferState.SUCCEEDED
    (ev,) = b.drain_webhooks()
    assert (ev.type, ev.reference, ev.amount) == ("transfer.succeeded", "r1", Money.of("1000", "NGN"))
    assert b.drain_webhooks() == []


def test_beneficiary_verification_reports_registration_time() -> None:
    b = bank()
    ok = b.verify_beneficiary("0123456789", "044")
    assert ok.exists
    assert ok.account_name == "Ada Obi"
    assert ok.registered_at == T0 - timedelta(days=30)
    assert not b.verify_beneficiary("9999999999", "044").exists


@pytest.mark.parametrize(
    ("request_", "code"),
    [
        (req(naira="2000000"), "insufficient_funds"),
        (req(acct="9999999999"), "unknown_beneficiary"),
        (TransferRequest("r", Money.of("5", "USD"), "0123456789", "044"), "unsupported_currency"),
        (req(naira="0"), "invalid_amount"),
    ],
)
def test_rejections_move_no_money(request_: TransferRequest, code: str) -> None:
    b = bank()
    with pytest.raises(ProviderRejectedError) as e:
        b.initiate_transfer(request_)
    assert e.value.code == code
    assert b.executed() == []
    assert b.balances["NGN"] == Money.of("1000000", "NGN")


def test_same_reference_is_deduplicated_and_a_changed_request_is_refused() -> None:
    b = bank()
    first = b.initiate_transfer(req())
    again = b.initiate_transfer(req())
    assert again.duplicate
    assert again.provider_id == first.provider_id
    assert len(b.executed()) == 1
    with pytest.raises(ProviderRejectedError, match="duplicate_reference"):
        b.initiate_transfer(req(naira="2000"))


def test_without_provider_dedup_a_retry_pays_twice() -> None:
    b = bank(dedupe_references=False)
    b.initiate_transfer(req())
    b.initiate_transfer(req())
    assert len(b.executed()) == 2  # this is why Guard deduplicates on its own (spec 5.4)


def test_faults_are_scripted_per_call() -> None:
    b = bank()
    b.inject(Fault.UNAVAILABLE, Fault.TIMEOUT_BEFORE, (Fault.REJECT, "do_not_honour"), Fault.TIMEOUT_AFTER)
    with pytest.raises(ProviderUnavailableError):
        b.initiate_transfer(req("a"))
    with pytest.raises(ProviderTimeoutError):
        b.initiate_transfer(req("b"))
    with pytest.raises(ProviderRejectedError, match="do_not_honour"):
        b.initiate_transfer(req("c"))
    assert b.executed() == []  # none of the first three moved money
    with pytest.raises(ProviderTimeoutError):
        b.initiate_transfer(req("d"))
    assert [r.reference for r in b.executed()] == ["d"]  # timed out, but the money moved
    assert b.transfer_status("d").state is TransferState.PENDING  # the status query is how a caller finds out
    assert b.initiate_transfer(req("d")).duplicate  # and a same-reference retry does not pay twice


def test_settlement_failure_refunds() -> None:
    b = bank()
    b.inject(Fault.FAIL_ON_SETTLE)
    b.initiate_transfer(req())
    (s,) = b.settle()
    assert (s.state, s.failure_code) == (TransferState.FAILED, "beneficiary_bank_rejected")
    assert b.balances["NGN"] == Money.of("1000000", "NGN")
    assert [e.type for e in b.drain_webhooks()] == ["transfer.failed"]


def test_duplicate_webhooks_share_one_event_id() -> None:
    b = bank(duplicate_webhooks=2)
    b.initiate_transfer(req())
    b.settle()
    evs = b.drain_webhooks()
    assert len(evs) == 3
    assert len({e.event_id for e in evs}) == 1


def test_settle_selected_references_only() -> None:
    b = bank()
    b.initiate_transfer(req("a"))
    b.initiate_transfer(req("b"))
    b.settle(["b"])
    assert b.transfer_status("a").state is TransferState.PENDING
    assert b.transfer_status("b").state is TransferState.SUCCEEDED


def test_status_of_unknown_reference() -> None:
    with pytest.raises(ProviderRejectedError, match="not_found"):
        bank().transfer_status("nope")


def test_balance_currency_must_match_its_key() -> None:
    with pytest.raises(ValueError, match="balance for USD"):
        MockBank(balances={"USD": Money.of("1", "NGN")})
