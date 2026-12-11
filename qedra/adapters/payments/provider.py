"""Generic payout interface (spec 8.3): verify a beneficiary, initiate a transfer, check its status.

Every provider adapter (the mock bank now, real sandboxes from M10 once the owner chooses them) implements
``PayoutProvider``. Amounts are ``Money`` (integer minor units with an explicit asset, rule 5).

Errors are split by what the caller knows afterwards, because that decides what Guard may do next:

* ``ProviderRejectedError``: the provider definitely did not move money (validation, insufficient funds, unknown
  beneficiary). Safe to report as failed.
* ``ProviderTimeoutError``: the outcome is unknown; money may or may not have moved. The only safe follow-up is a status
  query or a retry with the same reference (idempotent), never a fresh transfer.
* ``ProviderUnavailableError``: the request was refused before processing (e.g. HTTP 503 with no side effect).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from qedra.core.models.money import Money


class ProviderError(Exception):
    """Base of every provider failure."""


class ProviderRejectedError(ProviderError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


class ProviderTimeoutError(ProviderError):
    """Outcome unknown: query the status, or retry with the same reference."""


class ProviderUnavailableError(ProviderError):
    """Refused before processing; nothing happened."""


class TransferState(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REVERSED = "reversed"


@dataclass(frozen=True)
class BeneficiaryCheck:
    account_number: str
    bank_code: str
    exists: bool
    account_name: str | None = None
    registered_at: datetime | None = None  # first registered with this provider, when the provider knows it


@dataclass(frozen=True)
class TransferRequest:
    reference: str  # the caller's idempotency reference; same reference + same request = same transfer
    amount: Money
    account_number: str
    bank_code: str
    narration: str = ""


@dataclass(frozen=True)
class TransferReceipt:
    reference: str
    provider_id: str
    state: TransferState
    amount: Money
    failure_code: str | None = None
    duplicate: bool = False  # True when the provider recognised the reference and returned the earlier transfer


@runtime_checkable
class PayoutProvider(Protocol):
    name: str

    def verify_beneficiary(self, account_number: str, bank_code: str) -> BeneficiaryCheck: ...

    def initiate_transfer(self, request: TransferRequest) -> TransferReceipt: ...

    def transfer_status(self, reference: str) -> TransferReceipt: ...
