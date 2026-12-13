"""Flutterwave v3 payout adapter (M10), for test mode unless explicitly told it is live.

API (Flutterwave docs, read 2026-12-13; the v3 transfer reference is served from Flutterwave's docs mirror):
``Authorization: Bearer <secret key>`` on https://api.flutterwave.com/v3; ``POST /accounts/resolve`` (verify a
beneficiary), ``POST /transfers`` (``account_bank``, ``account_number``, ``amount``, ``currency``, ``reference``,
``narration``), ``GET /transfers?reference=...``. Statuses seen: NEW, PENDING, SUCCESSFUL, FAILED.

Test mode: transfers stay PENDING unless the reference ends with ``_PMCK`` (succeed) or ``_PMCK_ST_F`` (fail),
optionally followed by ``DU_<minutes>``; Access Bank (044) test accounts 0690000031 onwards.

Amounts: the API takes whole naira (int32); this adapter refuses amounts with kobo rather than round them, and
checks that every answer repeats the amount sent. Observed behaviour is in docs/PROVIDER_QUIRKS.md. Failures are
classified by ``http_provider.call_json``.
"""

from __future__ import annotations

import os
import re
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

BASE_URL = "https://api.flutterwave.com/v3"
TEST_BANK_CODE = "044"
TEST_ACCOUNT = "0690000031"
_REFERENCE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
_NUBAN = re.compile(r"^\d{10}$")
_BANK = re.compile(r"^\d{3,6}$")
_KOBO = 100

_STATES = {
    "SUCCESSFUL": TransferState.SUCCEEDED,
    "FAILED": TransferState.FAILED,
    "NEW": TransferState.PENDING,
    "PENDING": TransferState.PENDING,
}


class LiveKeyRefusedError(ProviderUnavailableError):
    """A live Flutterwave key was given and the adapter was not told that is intended."""


class FlutterwaveProvider:
    name = "flutterwave"

    def __init__(
        self,
        secret_key: str | None = None,
        *,
        live: bool = False,
        base_url: str = BASE_URL,
        timeout_s: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = secret_key if secret_key is not None else os.environ.get("FLUTTERWAVE_SECRET_KEY", "")
        if not key:
            raise ValueError("FLUTTERWAVE_SECRET_KEY is not set")
        if key.startswith("FLWSECK-") and not live:
            raise LiveKeyRefusedError("a live Flutterwave key was given without live=True")
        self.live = live
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout_s)
        self._headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def _call(self, method: str, path: str, *, money_moving: bool = False, **kw: Any) -> dict[str, Any]:
        return call_json(
            self._client, "flutterwave", method, path, headers=self._headers, money_moving=money_moving,
            succeeded=lambda b: b.get("status") == "success", **kw,
        )  # fmt: skip

    # ---- PayoutProvider -----------------------------------------------------------------------------------------

    def verify_beneficiary(self, account_number: str, bank_code: str) -> BeneficiaryCheck:
        _check_account(account_number, bank_code)
        try:
            body = self._call("POST", "/accounts/resolve", json={"account_number": account_number,
                                                                  "account_bank": bank_code})  # fmt: skip
        except ProviderRejectedError:
            return BeneficiaryCheck(account_number, bank_code, exists=False)
        data = body["data"]
        name = str(data.get("account_name") or "") if isinstance(data, dict) else ""
        return BeneficiaryCheck(account_number, bank_code, True, name or None)

    def initiate_transfer(self, request: TransferRequest) -> TransferReceipt:
        if request.amount.asset.code != "NGN":
            raise ProviderRejectedError("unsupported_currency", "this adapter sends NGN bank transfers only")
        if request.amount.minor <= 0:
            raise ProviderRejectedError("invalid_amount", "amount must be positive")
        if request.amount.minor % _KOBO:
            raise ProviderRejectedError("invalid_amount", "Flutterwave transfers take whole naira; refusing to round")
        if not _REFERENCE.fullmatch(request.reference):
            raise ProviderRejectedError(
                "invalid_reference", "references are 1-100 characters of A-Z, a-z, 0-9, - and _"
            )
        _check_account(request.account_number, request.bank_code)
        body = self._call(
            "POST",
            "/transfers",
            money_moving=True,
            json={"account_bank": request.bank_code, "account_number": request.account_number,
                  "amount": request.amount.minor // _KOBO, "currency": "NGN", "debit_currency": "NGN",
                  "reference": request.reference, "narration": request.narration[:100] or request.reference},
        )  # fmt: skip
        data = body["data"]
        if not isinstance(data, dict):
            raise ProviderTimeoutError("flutterwave: transfer answer without an object: outcome unknown")
        return self._receipt(data, request.reference, request.amount)

    def transfer_status(self, reference: str) -> TransferReceipt:
        if not _REFERENCE.fullmatch(reference):
            raise ProviderRejectedError("invalid_reference", "not a Flutterwave reference")
        body = self._call("GET", "/transfers", params={"reference": reference})
        rows = (
            [r for r in body["data"] if isinstance(r, dict) and r.get("reference") == reference]
            if isinstance(body["data"], list)
            else []
        )
        if not rows:
            raise ProviderRejectedError("not_found", f"no transfer with reference {reference!r}")
        if len(rows) > 1:  # should not happen; never pick one silently
            raise ProviderUnavailableError(f"flutterwave: {len(rows)} transfers share reference {reference!r}")
        amount = rows[0].get("amount")
        if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount != int(amount):
            raise ProviderUnavailableError("flutterwave: transfer without a whole-naira amount")
        return self._receipt(rows[0], reference, Money.from_minor(int(amount) * _KOBO, "NGN"))

    def _receipt(self, data: dict[str, Any], reference: str, amount: Money) -> TransferReceipt:
        if str(data.get("reference", "")) != reference:
            raise ProviderTimeoutError("flutterwave answered for a different reference: outcome unknown")
        got = data.get("amount")
        if isinstance(got, bool) or not isinstance(got, (int, float)) or got * _KOBO != amount.minor:
            raise ProviderTimeoutError("flutterwave answered with a different amount: outcome unknown")
        if str(data.get("currency", "NGN")) != "NGN":
            raise ProviderTimeoutError("flutterwave answered with a different currency: outcome unknown")
        status = str(data.get("status", "")).upper()
        state = _STATES.get(status, TransferState.PENDING)  # an unknown status is never read as an outcome
        failure = str(data.get("complete_message") or "failed")[:200] if state is TransferState.FAILED else None
        return TransferReceipt(reference, str(data.get("id", "")), state, amount, failure_code=failure)


def _check_account(account_number: str, bank_code: str) -> None:
    if not _NUBAN.fullmatch(account_number):
        raise ProviderRejectedError("invalid_account", "a NUBAN account number is 10 digits")
    if not _BANK.fullmatch(bank_code):
        raise ProviderRejectedError("invalid_bank_code", "bank codes are 3 to 6 digits")
