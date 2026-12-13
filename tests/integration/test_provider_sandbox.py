"""M10 gate: real provider test-mode transfers allowed, blocked and held correctly through Guard.

Opt-in only: set ``QEDRA_PROVIDER_SANDBOX=flutterwave`` (the test key is injected by the environment's
network proxy; the adapter sends a placeholder). CI holds no provider keys, so these tests are skipped there.

What each test proves, with the provider as the witness:
- allowed:  Guard allows, the provider records exactly one transfer with that reference and amount;
- denied:   Guard denies, the provider has no transfer with that reference at all;
- held:     nothing reaches the provider until approval; after approval it is sent once, and a second
            release is refused by Guard;
- retry:    a same-reference retry is answered by Guard as a duplicate and never re-sent.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from qedra.adapters.payments.decorator import GuardDeniedError, GuardDuplicateError, GuardHeldError, guarded
from qedra.adapters.payments.flutterwave import TEST_ACCOUNT, TEST_BANK_CODE, FlutterwaveProvider
from qedra.adapters.payments.guard import Caller, GuardService, static_context
from qedra.adapters.payments.provider import ProviderRejectedError, TransferReceipt, TransferRequest, TransferState
from qedra.adapters.payments.schema_import import import_mcp_tools, parse_overlay
from qedra.core.models.context import BeneficiaryRecord, UserFacts
from qedra.core.models.money import Money
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import ApprovalRefusedError, GuardEngine
from qedra.core.runtime.store import Store, make_engine

pytestmark = [
    pytest.mark.provider_sandbox,
    pytest.mark.skipif(
        os.environ.get("QEDRA_PROVIDER_SANDBOX") != "flutterwave",
        reason="opt-in: set QEDRA_PROVIDER_SANDBOX=flutterwave to send Flutterwave test-mode transfers",
    ),
]

TOOL = {
    "name": "transfer_funds",
    "inputSchema": {
        "type": "object",
        "properties": {"amount": {"type": "integer"}, "to": {"type": "string"}, "reference": {"type": "string"}},
        "required": ["amount", "to", "reference"],
    },
}
OVERLAY = parse_overlay(
    {"transfer_funds": {"idempotency_field": "reference", "fields": {"amount": {"money": {"assets": ["NGN"]}}}}}
)
# Small naira limits so test transfers stay tiny.
POLICY = """
policy payouts for tool "transfer_funds" {
  deny "over hard cap" when call.amount > 5_000 NGN
  require_approval("finance_lead") when call.amount > 1_000 NGN
  allow when user.role in ["ops", "finance_lead"]
}
"""
OPS = UserFacts(id="u-ops", roles=frozenset({"ops"}), role="ops")
LEAD = UserFacts(id="u-lead", roles=frozenset({"finance_lead"}), role="finance_lead")
CALLER = Caller(tenant="t1", agent_id="payout-agent", user=OPS)


def kobo(naira: int) -> int:
    return naira * 100


def new_ref() -> str:
    return "qedra-m10-" + uuid.uuid4().hex[:12]


def settle(p: FlutterwaveProvider, ref: str, timeout_s: float = 60) -> TransferReceipt:
    deadline = time.monotonic() + timeout_s
    while True:
        r = p.transfer_status(ref)  # raises if the provider holds 0 (rejected) or >1 (unavailable) transfers
        if r.state is not TransferState.PENDING or time.monotonic() > deadline:
            return r
        time.sleep(5)


def assert_never_sent(p: FlutterwaveProvider, ref: str) -> None:
    with pytest.raises(ProviderRejectedError) as e:
        p.transfer_status(ref)
    assert e.value.code == "not_found"


@pytest.fixture
def env() -> tuple[GuardService, FlutterwaveProvider, Any]:
    now = datetime.now(UTC)
    (rep,) = import_mcp_tools([TOOL], OVERLAY)
    engine = GuardEngine(Store(make_engine("sqlite:///:memory:")))
    engine.activate(check(parse_one(POLICY), rep.binding), now)
    ben = BeneficiaryRecord(id=TEST_ACCOUNT, first_seen=now - timedelta(days=30), verification_tier=2, country="NG")
    svc = GuardService(engine, static_context({TEST_ACCOUNT: ben}), idempotency_fields={"transfer_funds": "reference"})
    provider = FlutterwaveProvider(secret_key=os.environ.get("FLUTTERWAVE_SECRET_KEY", "proxy-injected"))

    @guarded("transfer_funds", service=svc, caller=CALLER)
    def transfer_funds(amount: int, to: str, reference: str) -> TransferReceipt:
        return provider.initiate_transfer(
            TransferRequest(reference, Money.from_minor(amount, "NGN"), to, TEST_BANK_CODE, "qedra m10 gate")
        )

    return svc, provider, transfer_funds


def test_allowed_transfer_reaches_the_provider_once_and_succeeds(
    env: tuple[GuardService, FlutterwaveProvider, Any],
) -> None:
    _, p, transfer = env
    ref = new_ref()
    sent = transfer(amount=kobo(100), to=TEST_ACCOUNT, reference=ref)
    assert sent.reference == ref
    assert sent.amount == Money.of("100", "NGN")
    final = settle(p, ref)
    assert final.amount == Money.of("100", "NGN")
    assert final.state is TransferState.SUCCEEDED, f"provider outcome {final.state} ({final.failure_code})"


def test_denied_transfer_never_reaches_the_provider(env: tuple[GuardService, FlutterwaveProvider, Any]) -> None:
    _, p, transfer = env
    ref = new_ref()
    with pytest.raises(GuardDeniedError, match="over hard cap"):
        transfer(amount=kobo(6_000), to=TEST_ACCOUNT, reference=ref)
    assert_never_sent(p, ref)


def test_held_transfer_is_sent_only_after_approval_and_only_once(
    env: tuple[GuardService, FlutterwaveProvider, Any],
) -> None:
    svc, p, transfer = env
    ref = new_ref()
    with pytest.raises(GuardHeldError) as held:
        transfer(amount=kobo(2_000), to=TEST_ACCOUNT, reference=ref)
    assert held.value.required_roles == frozenset({"finance_lead"})
    assert_never_sent(p, ref)

    svc.approve(CALLER.tenant, held.value.action_id, LEAD)
    sent = transfer.execute_approved(held.value.action_id)
    assert sent.reference == ref
    with pytest.raises(ApprovalRefusedError, match="already released"):
        transfer.execute_approved(held.value.action_id)  # released once; Guard refuses a second release
    final = settle(p, ref)  # exactly one transfer with this reference at the provider
    assert final.amount == Money.of("2000", "NGN")
    assert final.state is TransferState.SUCCEEDED, f"provider outcome {final.state} ({final.failure_code})"


def test_same_reference_retry_is_not_sent_again(env: tuple[GuardService, FlutterwaveProvider, Any]) -> None:
    _, p, transfer = env
    ref = new_ref()
    transfer(amount=kobo(100), to=TEST_ACCOUNT, reference=ref)
    with pytest.raises(GuardDuplicateError):
        transfer(amount=kobo(100), to=TEST_ACCOUNT, reference=ref)
    assert settle(p, ref).amount == Money.of("100", "NGN")  # still exactly one at the provider
