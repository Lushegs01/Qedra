"""Stripe payout adapter: Stripe Connect transfers to connected accounts, test mode unless told it is live.

Opens QEDRA beyond Africa-focused providers: a platform moves money from its Stripe balance to a connected account
(a marketplace seller, a contractor, a subsidiary), which Stripe then pays out to that account's bank.

API (docs.stripe.com, Connect "transfers"): ``Authorization: Bearer <secret key>`` on https://api.stripe.com, form
bodies. ``POST /v1/transfers`` (``amount`` in the currency's smallest unit, lowercase ``currency``, ``destination``
``acct_...``); ``GET /v1/transfers?transfer_group=`` to find one; ``GET /v1/accounts/{id}`` for the beneficiary.

How QEDRA's interface maps onto it:

* the beneficiary's ``account_number`` is the connected account id (``acct_...``); ``bank_code`` is unused ("");
* the caller's reference becomes the transfer's ``transfer_group`` and ``metadata[qedra_reference]`` (to find it
  again) and the ``Idempotency-Key`` (``qedra-<reference>``), so a retry with the same reference within Stripe's
  idempotency window returns the original transfer instead of paying twice (``duplicate=True``), and the same
  reference with a different amount is refused by Stripe;
* a created transfer has moved the money to the connected account's balance: SUCCEEDED; ``reversed``: REVERSED; a
  partial reversal is reported as REVERSED with ``partial_reversal``, never as success.

Fail closed, as the other adapters (``http_provider``): connect failure = unavailable; timeout, 5xx or 409 on the
money-moving call = outcome unknown (retry only with the same reference, or look the transfer up); 401/403/429 =
unavailable; any other 4xx = rejected (nothing moved). A live key needs ``live=True``, and any answer with
``livemode: true`` under a test adapter is refused before it can be acted on.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from qedra.core.models.money import AssetKind, Money

from .provider import (
    BeneficiaryCheck,
    ProviderRejectedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransferReceipt,
    TransferRequest,
    TransferState,
)

BASE_URL = "https://api.stripe.com"
_ACCOUNT = re.compile(r"^acct_[A-Za-z0-9]{6,64}$")
_REFERENCE = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")
# Stripe takes these three-decimal currencies in thousandths, but only in multiples of 10 (docs: "Special cases").
_THREE_DECIMAL = {"BHD", "JOD", "KWD", "OMR", "TND"}


class LiveModeRefusedError(ProviderUnavailableError):
    """A live Stripe key or a livemode answer, and the adapter was not told that is intended."""


class StripeProvider:
    name = "stripe"

    def __init__(
        self,
        secret_key: str | None = None,
        *,
        live: bool = False,
        base_url: str = BASE_URL,
        timeout_s: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = secret_key if secret_key is not None else os.environ.get("STRIPE_SECRET_KEY", "")
        if not key:
            raise ValueError("STRIPE_SECRET_KEY is not set")
        if key.startswith(("sk_live_", "rk_live_")) and not live:
            raise LiveModeRefusedError("a live Stripe key was given without live=True")
        self.live = live
        self._client = client or httpx.Client(base_url=base_url, timeout=timeout_s)
        self._auth = {"Authorization": f"Bearer {key}"}

    # ---- HTTP ---------------------------------------------------------------------------------------------------

    def _call(
        self, method: str, path: str, *, money_moving: bool = False, headers: dict[str, str] | None = None, **kw: Any
    ) -> tuple[dict[str, Any], httpx.Headers]:
        def unknown(why: str) -> Exception:
            return (ProviderTimeoutError(f"stripe: {why}: outcome unknown") if money_moving
                    else ProviderUnavailableError(f"stripe: {why}"))  # fmt: skip

        try:
            r = self._client.request(method, path, headers={**self._auth, **(headers or {})}, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            raise ProviderUnavailableError(f"stripe unreachable: {type(e).__name__}") from e
        except httpx.HTTPError as e:  # sent, answer lost: it may have been processed
            raise unknown(type(e).__name__) from e
        if r.status_code >= 500:
            raise unknown(f"HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError as e:
            raise unknown(f"HTTP {r.status_code}, unreadable answer") from e
        if not isinstance(body, dict):
            raise unknown(f"HTTP {r.status_code}, unexpected answer")
        if r.status_code == 409:  # an idempotent request still in flight elsewhere
            raise unknown("HTTP 409 (same reference being processed)")
        err = _obj(body.get("error"))
        message = str(err.get("message", ""))[:300]
        if r.status_code in {401, 403, 429}:
            raise ProviderUnavailableError(f"stripe HTTP {r.status_code}: {message[:200]}")
        if r.status_code >= 400:
            code = err.get("code") or err.get("type")
            raise ProviderRejectedError(code if isinstance(code, str) and code else f"http_{r.status_code}", message)
        if body.get("livemode") is True and not self.live:
            raise LiveModeRefusedError("stripe answered in live mode; refusing to act on it")
        return body, r.headers

    # ---- PayoutProvider -----------------------------------------------------------------------------------------

    def verify_beneficiary(self, account_number: str, bank_code: str = "") -> BeneficiaryCheck:
        """The connected account exists and may receive transfers (its ``transfers`` capability is active)."""
        _check_account(account_number)
        try:
            acct, _ = self._call("GET", f"/v1/accounts/{account_number}")
        except ProviderRejectedError:
            return BeneficiaryCheck(account_number, bank_code, exists=False)
        caps = _obj(acct.get("capabilities"))
        profile = _obj(acct.get("business_profile"))
        created = acct.get("created")
        return BeneficiaryCheck(
            account_number,
            bank_code,
            exists=caps.get("transfers") == "active",
            account_name=str(profile.get("name") or "") or None,
            registered_at=datetime.fromtimestamp(created, UTC) if isinstance(created, int) else None,
        )

    def initiate_transfer(self, request: TransferRequest) -> TransferReceipt:
        _check_account(request.account_number)
        if not _REFERENCE.fullmatch(request.reference):
            raise ProviderRejectedError("invalid_reference", "references are 1-200 characters of A-Z a-z 0-9 _ . : -")
        if request.amount.minor <= 0:
            raise ProviderRejectedError("invalid_amount", "amount must be positive")
        code = request.amount.asset.code
        if request.amount.asset.kind is not AssetKind.FIAT:
            raise ProviderRejectedError("unsupported_currency", "Stripe transfers move fiat currencies only")
        if code in _THREE_DECIMAL and request.amount.minor % 10:
            raise ProviderRejectedError("invalid_amount", f"Stripe takes {code} in multiples of 0.010, not rounded")
        form = {
            "amount": str(request.amount.minor),
            "currency": code.lower(),
            "destination": request.account_number,
            "transfer_group": request.reference,
            "metadata[qedra_reference]": request.reference,
            "description": request.narration[:350] or request.reference,
        }
        body, headers = self._call("POST", "/v1/transfers", money_moving=True, data=form,
                                   headers={"Idempotency-Key": f"qedra-{request.reference}"})  # fmt: skip
        rec = self._receipt(body, request.reference, request.amount)
        if headers.get("idempotent-replayed") == "true":
            return TransferReceipt(rec.reference, rec.provider_id, rec.state, rec.amount, rec.failure_code, True)
        return rec

    def transfer_status(self, reference: str) -> TransferReceipt:
        if not _REFERENCE.fullmatch(reference):
            raise ProviderRejectedError("invalid_reference", "not a QEDRA reference")
        body, _ = self._call("GET", "/v1/transfers", params={"transfer_group": reference, "limit": 3})
        items = body.get("data")
        if not isinstance(items, list):
            raise ProviderUnavailableError("stripe: transfer list without data")
        if not items:
            raise ProviderRejectedError("not_found", f"no transfer with reference {reference!r}")
        if len(items) > 1:  # never guess which one is "the" transfer
            raise ProviderUnavailableError(f"stripe: {len(items)} transfers share reference {reference!r}")
        t = items[0]
        if not isinstance(t, dict):
            raise ProviderUnavailableError("stripe: unexpected transfer")
        amount, currency = t.get("amount"), t.get("currency")
        if not isinstance(amount, int) or isinstance(amount, bool) or not isinstance(currency, str):
            raise ProviderUnavailableError("stripe: transfer without an integer amount and a currency")
        return self._receipt(t, reference, Money.from_minor(amount, currency.upper()))

    def _receipt(self, t: dict[str, Any], reference: str, amount: Money) -> TransferReceipt:
        if t.get("livemode") is True and not self.live:
            raise LiveModeRefusedError("stripe answered in live mode; refusing to act on it")
        meta = _obj(t.get("metadata"))
        if t.get("transfer_group") != reference and meta.get("qedra_reference") != reference:
            raise ProviderTimeoutError("stripe answered for a different reference: outcome unknown")
        if t.get("amount") != amount.minor or str(t.get("currency", "")).upper() != amount.asset.code:
            raise ProviderTimeoutError("stripe answered with a different amount: outcome unknown")
        tid = str(t.get("id", ""))
        if not tid.startswith("tr_"):
            raise ProviderTimeoutError("stripe answered without a transfer id: outcome unknown")
        reversed_ = t.get("amount_reversed")
        if t.get("reversed") is True:
            return TransferReceipt(reference, tid, TransferState.REVERSED, amount, failure_code="reversed")
        if isinstance(reversed_, int) and reversed_ > 0:
            return TransferReceipt(reference, tid, TransferState.REVERSED, amount, failure_code="partial_reversal")
        return TransferReceipt(reference, tid, TransferState.SUCCEEDED, amount)


def _check_account(account_number: str) -> None:
    if not _ACCOUNT.fullmatch(account_number):
        raise ProviderRejectedError("invalid_account", "a Stripe connected account id looks like acct_...")


def _obj(v: object) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}
