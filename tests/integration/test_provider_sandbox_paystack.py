"""M10 gate on Paystack test mode: transfers allowed, blocked and held correctly through Guard, with Paystack as
the witness (same four checks as test_provider_sandbox.py for Flutterwave).

Opt-in only: ``QEDRA_PROVIDER_SANDBOX=paystack`` and ``QEDRA_PAYSTACK_TEST_RECIPIENT=RCP_...``, a test-mode recipient
made from a test card's authorization (docs/PROVIDER_QUIRKS.md P-4: NUBAN test recipients cannot be created). The
test key is injected by the environment's network proxy; the adapter sends a placeholder. Before any transfer the
adapter checks that Paystack answers from a *test* integration and refuses otherwise (P-7).
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from qedra.adapters.payments.decorator import GuardDeniedError, GuardDuplicateError, GuardHeldError, guarded
from qedra.adapters.payments.guard import Caller, GuardService, static_context
from qedra.adapters.payments.paystack import PaystackProvider
from qedra.adapters.payments.provider import ProviderRejectedError, TransferReceipt, TransferRequest, TransferState
from qedra.adapters.payments.schema_import import import_mcp_tools
from qedra.core.models.context import BeneficiaryRecord
from qedra.core.models.money import Money
from qedra.core.plx.parser import parse_one
from qedra.core.plx.types import check
from qedra.core.runtime.engine import ApprovalRefusedError, GuardEngine
from qedra.core.runtime.store import Store, make_engine
from tests.integration.test_provider_sandbox import CALLER, LEAD, OVERLAY, POLICY, TOOL, kobo

pytestmark = [
    pytest.mark.provider_sandbox,
    pytest.mark.skipif(
        os.environ.get("QEDRA_PROVIDER_SANDBOX") != "paystack" or not os.environ.get("QEDRA_PAYSTACK_TEST_RECIPIENT"),
        reason="opt-in: set QEDRA_PROVIDER_SANDBOX=paystack and QEDRA_PAYSTACK_TEST_RECIPIENT",
    ),
]

ACCOUNT, BANK = "0000000001", "057"  # the beneficiary as the agent names it; mapped to the test recipient


def new_ref() -> str:
    return "qedra-m10-" + uuid.uuid4().hex[:12]


def settle(p: PaystackProvider, ref: str, timeout_s: float = 60) -> TransferReceipt:
    deadline = time.monotonic() + timeout_s
    while True:
        r = p.transfer_status(ref)
        if r.state is not TransferState.PENDING or time.monotonic() > deadline:
            return r
        time.sleep(3)


def assert_never_sent(p: PaystackProvider, ref: str) -> None:
    with pytest.raises(ProviderRejectedError) as e:
        p.transfer_status(ref)
    assert e.value.code == "not_found"


@pytest.fixture
def env() -> tuple[GuardService, PaystackProvider, Any]:
    now = datetime.now(UTC)
    (rep,) = import_mcp_tools([TOOL], OVERLAY)
    engine = GuardEngine(Store(make_engine("sqlite:///:memory:")))
    engine.activate(check(parse_one(POLICY), rep.binding), now)
    ben = BeneficiaryRecord(id=ACCOUNT, first_seen=now - timedelta(days=30), verification_tier=2, country="NG")
    svc = GuardService(engine, static_context({ACCOUNT: ben}), idempotency_fields={"transfer_funds": "reference"})
    provider = PaystackProvider(secret_key=os.environ.get("PAYSTACK_SECRET_KEY", "sk_test_proxy_injected"))
    provider.use_recipient(ACCOUNT, BANK, os.environ["QEDRA_PAYSTACK_TEST_RECIPIENT"])

    @guarded("transfer_funds", service=svc, caller=Caller(tenant=CALLER.tenant, agent_id=CALLER.agent_id,
                                                           user=CALLER.user))  # fmt: skip
    def transfer_funds(amount: int, to: str, reference: str) -> TransferReceipt:
        return provider.initiate_transfer(
            TransferRequest(reference, Money.from_minor(amount, "NGN"), to, BANK, "qedra m10 gate")
        )

    return svc, provider, transfer_funds


def test_allowed_transfer_reaches_paystack_once_and_succeeds(env: tuple[GuardService, PaystackProvider, Any]) -> None:
    _, p, transfer = env
    ref = new_ref()
    sent = transfer(amount=kobo(100), to=ACCOUNT, reference=ref)
    assert (sent.reference, sent.amount) == (ref, Money.of("100", "NGN"))
    final = settle(p, ref)
    assert final.amount == Money.of("100", "NGN")
    assert final.state is TransferState.SUCCEEDED, f"paystack outcome {final.state} ({final.failure_code})"


def test_denied_transfer_never_reaches_paystack(env: tuple[GuardService, PaystackProvider, Any]) -> None:
    _, p, transfer = env
    ref = new_ref()
    with pytest.raises(GuardDeniedError, match="over hard cap"):
        transfer(amount=kobo(6_000), to=ACCOUNT, reference=ref)
    assert_never_sent(p, ref)


def test_held_transfer_is_sent_only_after_approval_and_only_once(
    env: tuple[GuardService, PaystackProvider, Any],
) -> None:
    svc, p, transfer = env
    ref = new_ref()
    with pytest.raises(GuardHeldError) as held:
        transfer(amount=kobo(2_000), to=ACCOUNT, reference=ref)
    assert_never_sent(p, ref)
    svc.approve(CALLER.tenant, held.value.action_id, LEAD)
    assert transfer.execute_approved(held.value.action_id).reference == ref
    with pytest.raises(ApprovalRefusedError, match="already released"):
        transfer.execute_approved(held.value.action_id)
    final = settle(p, ref)
    assert final.amount == Money.of("2000", "NGN")
    assert final.state is TransferState.SUCCEEDED, f"paystack outcome {final.state} ({final.failure_code})"


def test_same_reference_retry_is_not_sent_again(env: tuple[GuardService, PaystackProvider, Any]) -> None:
    _, p, transfer = env
    ref = new_ref()
    transfer(amount=kobo(100), to=ACCOUNT, reference=ref)
    with pytest.raises(GuardDuplicateError):
        transfer(amount=kobo(100), to=ACCOUNT, reference=ref)
    assert settle(p, ref).amount == Money.of("100", "NGN")
