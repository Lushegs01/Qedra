"""Paystack payout adapter (M10), against Paystack's test mode only unless explicitly told it is live.

API (docs-v2.paystack.com, read 2026-12-13): ``Authorization: Bearer <secret key>`` on https://api.paystack.co;
``GET /bank/resolve`` (verify a beneficiary), ``POST /transferrecipient`` (a NUBAN recipient, returns
``recipient_code``), ``POST /transfer`` (``source=balance``, amount in kobo, ``reference`` unique, lowercase,
``[a-z0-9_-]``), ``GET /transfer/verify/:reference``.

Failures are classified by ``http_provider.call_json``.

Paystack-specific behaviour observed in the sandbox is in docs/PROVIDER_QUIRKS.md.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Any

import httpx

from qedra.core.models.money import Money

from .http_provider import call_json
from .provider import (
    BeneficiaryCheck,
    ProviderRejectedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransferReceipt,
    TransferRequest,
    TransferState,
)

BASE_URL = "https://api.paystack.co"
TEST_BANK_CODE = "001"  # Paystack test mode resolves any account at this code as "TEST ACCOUNT ..."
_REFERENCE = re.compile(r"^[a-z0-9_-]{1,100}$")
_NUBAN = re.compile(r"^\d{10}$")
_BANK = re.compile(r"^\d{3,6}$")

_STATES = {
    "success": TransferState.SUCCEEDED,
    "failed": TransferState.FAILED,
    "reversed": TransferState.REVERSED,
    # still in flight, or waiting for an OTP that only a person in the Paystack dashboard can give
    "pending": TransferState.PENDING,
    "otp": TransferState.PENDING,
    "received": TransferState.PENDING,
    "processing": TransferState.PENDING,
    "queued": TransferState.PENDING,
}


class LiveModeRefusedError(ProviderUnavailableError):
    """The key belongs to a live Paystack integration and the adapter was not told that is intended."""


class PaystackProvider:
    name = "paystack"

    def __init__(
        self,
        secret_key: str | None = None,
        *,
        live: bool = False,
        base_url: str = BASE_URL,
        timeout_s: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = secret_key if secret_key is not None else os.environ.get("PAYSTACK_SECRET_KEY", "")
        if not key:
            raise ValueError("PAYSTACK_SECRET_KEY is not set")
        if key.startswith("sk_live_") and not live:
            raise LiveModeRefusedError("a live Paystack key was given without live=True")
        self.live = live
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout_s)
        self._headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        self._recipients: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()

    # ---- HTTP ---------------------------------------------------------------------------------------------------

    def _call(self, method: str, path: str, *, money_moving: bool = False, **kw: Any) -> dict[str, Any]:
        return call_json(
            self._client, "paystack", method, path, headers=self._headers, money_moving=money_moving,
            succeeded=lambda b: b.get("status") is True, **kw,
        )  # fmt: skip

    def _check_domain(self, data: dict[str, Any]) -> None:
        domain = data.get("domain")
        if domain == "live" and not self.live:
            raise LiveModeRefusedError("paystack answered from a live integration; refusing to move money")
        if domain not in {"test", "live"}:
            raise ProviderUnavailableError(f"paystack: unexpected domain {domain!r}")

    # ---- PayoutProvider -----------------------------------------------------------------------------------------

    def verify_beneficiary(self, account_number: str, bank_code: str) -> BeneficiaryCheck:
        _check_account(account_number, bank_code)
        try:
            out = self._call("GET", "/bank/resolve", params={"account_number": account_number, "bank_code": bank_code})
        except ProviderRejectedError:
            return BeneficiaryCheck(account_number, bank_code, exists=False)
        data = out["data"]
        assert isinstance(data, dict)  # noqa: S101 - _call returned it
        return BeneficiaryCheck(account_number, bank_code, True, str(data.get("account_name") or "") or None)

    def use_recipient(self, account_number: str, bank_code: str, recipient_code: str) -> None:
        """Send transfers for this beneficiary to an existing Paystack recipient instead of creating one.

        For recipients made in the Paystack dashboard or by another system, and for test mode, where
        ``POST /transferrecipient`` cannot resolve NUBAN test accounts (P-4) but a recipient made from a test card's
        authorization works. The recipient is fetched first: it must exist, be active and come from the same mode
        (test or live) as this adapter, or nothing is registered."""
        _check_account(account_number, bank_code)
        if not re.fullmatch(r"RCP_[A-Za-z0-9]{6,40}", recipient_code):
            raise ProviderRejectedError("invalid_recipient", "a Paystack recipient code looks like RCP_...")
        out = self._call("GET", f"/transferrecipient/{recipient_code}")
        data = out["data"]
        assert isinstance(data, dict)  # noqa: S101 - _call returned it
        self._check_domain(data)
        if data.get("recipient_code") != recipient_code or data.get("active") is False:
            raise ProviderRejectedError("invalid_recipient", "the recipient is unknown or inactive")
        if str(data.get("currency", "NGN")) != "NGN":
            raise ProviderRejectedError("unsupported_currency", "this adapter sends NGN transfers only")
        with self._lock:
            self._recipients[(account_number, bank_code)] = recipient_code

    def _recipient(self, account_number: str, bank_code: str) -> str:
        with self._lock:
            hit = self._recipients.get((account_number, bank_code))
        if hit is not None:
            return hit
        out = self._call(
            "POST",
            "/transferrecipient",
            json={"type": "nuban", "name": f"QEDRA beneficiary {account_number[-4:]}",
                  "account_number": account_number, "bank_code": bank_code, "currency": "NGN"},
        )  # fmt: skip
        data = out["data"]
        assert isinstance(data, dict)  # noqa: S101
        self._check_domain(data)
        code = str(data.get("recipient_code", ""))
        if not code.startswith("RCP_"):
            raise ProviderUnavailableError("paystack: recipient without a recipient_code")
        with self._lock:
            self._recipients[(account_number, bank_code)] = code
        return code

    def initiate_transfer(self, request: TransferRequest) -> TransferReceipt:
        if request.amount.asset.code != "NGN":
            raise ProviderRejectedError("unsupported_currency", "this adapter sends NGN bank transfers only")
        if request.amount.minor <= 0:
            raise ProviderRejectedError("invalid_amount", "amount must be positive")
        if not _REFERENCE.fullmatch(request.reference):
            raise ProviderRejectedError(
                "invalid_reference", "Paystack references are 1-100 characters of lowercase a-z, 0-9, '-' and '_'"
            )
        _check_account(request.account_number, request.bank_code)
        recipient = self._recipient(request.account_number, request.bank_code)
        out = self._call(
            "POST",
            "/transfer",
            money_moving=True,
            json={"source": "balance", "amount": request.amount.minor, "currency": "NGN", "recipient": recipient,
                  "reference": request.reference, "reason": request.narration[:100] or request.reference},
        )  # fmt: skip
        data = out["data"]
        assert isinstance(data, dict)  # noqa: S101
        return self._receipt(data, request.reference, request.amount)

    def transfer_status(self, reference: str) -> TransferReceipt:
        if not _REFERENCE.fullmatch(reference):
            raise ProviderRejectedError("invalid_reference", "not a Paystack reference")
        out = self._call("GET", f"/transfer/verify/{reference}")
        data = out["data"]
        assert isinstance(data, dict)  # noqa: S101
        amount = data.get("amount")
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise ProviderUnavailableError("paystack: transfer without an integer amount")
        return self._receipt(data, reference, Money.from_minor(amount, "NGN"))

    def _receipt(self, data: dict[str, Any], reference: str, amount: Money) -> TransferReceipt:
        self._check_domain(data)
        if str(data.get("reference", "")) != reference:
            raise ProviderTimeoutError("paystack answered for a different reference: outcome unknown")
        if data.get("amount") != amount.minor or str(data.get("currency", "NGN")) != "NGN":
            raise ProviderTimeoutError("paystack answered with a different amount: outcome unknown")
        status = str(data.get("status", ""))
        state = _STATES.get(status)
        if state is None:  # an unknown status is never read as success or failure
            state = TransferState.PENDING
        failure = status if state in {TransferState.FAILED, TransferState.REVERSED} else None
        if status == "otp":
            failure = "otp_required"
        return TransferReceipt(reference, str(data.get("transfer_code") or data.get("id") or ""), state, amount,
                               failure_code=failure)  # fmt: skip


def _check_account(account_number: str, bank_code: str) -> None:
    if not _NUBAN.fullmatch(account_number):
        raise ProviderRejectedError("invalid_account", "a NUBAN account number is 10 digits")
    if not _BANK.fullmatch(bank_code):
        raise ProviderRejectedError("invalid_bank_code", "bank codes are 3 to 6 digits")
