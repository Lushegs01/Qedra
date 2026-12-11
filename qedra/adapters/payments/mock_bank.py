"""Mock bank: a fully featured in-process payout provider for tests and demos (spec 8.3).

It behaves like a real payout API, with the failure modes that matter for Guard, all scripted (never random), so
every test and demo is reproducible:

* accounts: one funding balance per asset; a transfer debits it and a failed settlement refunds it;
* beneficiaries: a registry with names and registration times (the source of ``beneficiary(...).age`` facts);
* transfers: ``pending`` until ``settle()``, then ``succeeded`` or ``failed``;
* idempotency by reference (switchable: some providers do not dedupe, which is exactly when Guard's own dedup matters);
* faults (a queue applied to the next ``initiate_transfer`` calls): unavailable, reject, timeout *before* processing,
  and timeout *after* processing (money moved but the caller was told it timed out);
* webhooks with scripted duplicate delivery (the same event id delivered more than once);
* latency: an optional real delay per call.

Nothing here touches a network or real money.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from qedra.adapters.payments.provider import (
    BeneficiaryCheck,
    ProviderRejectedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransferReceipt,
    TransferRequest,
    TransferState,
)
from qedra.core.models.money import Money


class Fault(StrEnum):
    UNAVAILABLE = "unavailable"  # refused before processing: nothing happens
    REJECT = "reject"  # processed and declined: nothing moves
    TIMEOUT_BEFORE = "timeout_before"  # times out before processing: nothing happens, caller cannot know
    TIMEOUT_AFTER = "timeout_after"  # processed (money moved), then the caller is told it timed out
    FAIL_ON_SETTLE = "fail_on_settle"  # accepted as pending, fails at settlement and is refunded


@dataclass(frozen=True)
class WebhookEvent:
    event_id: str
    type: str  # "transfer.succeeded" | "transfer.failed"
    reference: str
    provider_id: str
    state: TransferState
    amount: Money
    at: datetime


@dataclass
class _Beneficiary:
    name: str
    registered_at: datetime


@dataclass
class _Transfer:
    request: TransferRequest
    provider_id: str
    state: TransferState
    created_at: datetime
    failure_code: str | None = None
    fail_on_settle: bool = False


@dataclass
class MockBank:
    balances: dict[str, Money] = field(default_factory=dict)  # asset code -> funding balance
    dedupe_references: bool = True
    duplicate_webhooks: int = 0  # extra deliveries of each webhook event
    latency_s: float = 0.0
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    name: str = "mock-bank"

    def __post_init__(self) -> None:
        for code, m in self.balances.items():
            if m.asset.code != code:
                raise ValueError(f"balance for {code} is in {m.asset.code}")
        self._lock = threading.Lock()
        self._beneficiaries: dict[tuple[str, str], _Beneficiary] = {}
        self._transfers: list[_Transfer] = []
        self._by_ref: dict[str, _Transfer] = {}
        self._faults: deque[tuple[Fault, str]] = deque()
        self._outbox: list[WebhookEvent] = []
        self._ids = itertools.count(1)
        self._events = itertools.count(1)
        self.calls: list[str] = []  # every API call, for tests ("initiate:<ref>", "status:<ref>", ...)

    # ---- setup -----------------------------------------------------------------------------------------------------

    def register_beneficiary(self, account_number: str, bank_code: str, name: str, at: datetime | None = None) -> None:
        with self._lock:
            self._beneficiaries[(account_number, bank_code)] = _Beneficiary(name, at or self.clock())

    def inject(self, *faults: Fault | tuple[Fault, str]) -> None:
        """Queue faults for the next ``initiate_transfer`` calls, one per call, in order."""
        with self._lock:
            for f in faults:
                self._faults.append(f if isinstance(f, tuple) else (f, "declined"))

    # ---- PayoutProvider ----------------------------------------------------------------------------------------------

    def verify_beneficiary(self, account_number: str, bank_code: str) -> BeneficiaryCheck:
        self._delay()
        with self._lock:
            self.calls.append(f"verify:{bank_code}")
            b = self._beneficiaries.get((account_number, bank_code))
        if b is None:
            return BeneficiaryCheck(account_number, bank_code, exists=False)
        return BeneficiaryCheck(account_number, bank_code, True, b.name, b.registered_at)

    def initiate_transfer(self, request: TransferRequest) -> TransferReceipt:
        self._delay()
        with self._lock:
            self.calls.append(f"initiate:{request.reference}")
            fault, code = self._faults.popleft() if self._faults else (None, "")
            if fault is Fault.UNAVAILABLE:
                raise ProviderUnavailableError("service unavailable")
            if fault is Fault.TIMEOUT_BEFORE:
                raise ProviderTimeoutError("request timed out")
            prior = self._by_ref.get(request.reference) if self.dedupe_references else None
            if prior is not None:
                if prior.request != request:
                    raise ProviderRejectedError("duplicate_reference", "reference reused with a different request")
                return self._receipt(prior, duplicate=True)
            if fault is Fault.REJECT:
                raise ProviderRejectedError(code, "declined by the bank")
            self._validate(request)
            t = _Transfer(request, f"mb_{next(self._ids):06d}", TransferState.PENDING, self.clock(),
                          fail_on_settle=fault is Fault.FAIL_ON_SETTLE)  # fmt: skip
            code_ = request.amount.asset.code
            self.balances[code_] = self.balances[code_] - request.amount
            self._transfers.append(t)
            self._by_ref.setdefault(request.reference, t)
            if fault is Fault.TIMEOUT_AFTER:
                raise ProviderTimeoutError("request timed out")  # money has moved; the caller does not know
            return self._receipt(t)

    def transfer_status(self, reference: str) -> TransferReceipt:
        self._delay()
        with self._lock:
            self.calls.append(f"status:{reference}")
            t = self._by_ref.get(reference)
            if t is None:
                raise ProviderRejectedError("not_found", f"no transfer with reference {reference!r}")
            return self._receipt(t)

    # ---- bank-side processing --------------------------------------------------------------------------------------

    def settle(self, references: Iterable[str] | None = None) -> list[TransferReceipt]:
        """Settle pending transfers (all, or the given references) and queue their webhooks."""
        wanted = set(references) if references is not None else None
        out: list[TransferReceipt] = []
        with self._lock:
            for t in self._transfers:
                if t.state is not TransferState.PENDING:
                    continue
                if wanted is not None and t.request.reference not in wanted:
                    continue
                if t.fail_on_settle:
                    t.state, t.failure_code = TransferState.FAILED, "beneficiary_bank_rejected"
                    code = t.request.amount.asset.code
                    self.balances[code] = self.balances[code] + t.request.amount  # refund
                else:
                    t.state = TransferState.SUCCEEDED
                ev = WebhookEvent(f"evt_{next(self._events):06d}", f"transfer.{t.state.value}", t.request.reference,
                                  t.provider_id, t.state, t.request.amount, self.clock())  # fmt: skip
                self._outbox.extend([ev] * (1 + self.duplicate_webhooks))
                out.append(self._receipt(t))
        return out

    def drain_webhooks(self) -> list[WebhookEvent]:
        """Every queued delivery, duplicates included, in delivery order."""
        with self._lock:
            out, self._outbox = self._outbox, []
        return out

    def executed(self) -> list[TransferRequest]:
        """Transfers that debited the funding account (including ones later refunded)."""
        with self._lock:
            return [t.request for t in self._transfers]

    # ---- internals -------------------------------------------------------------------------------------------------

    def _validate(self, r: TransferRequest) -> None:
        if r.amount.minor <= 0:
            raise ProviderRejectedError("invalid_amount", "amount must be positive")
        bal = self.balances.get(r.amount.asset.code)
        if bal is None:
            raise ProviderRejectedError("unsupported_currency", f"no {r.amount.asset.code} account")
        if (r.account_number, r.bank_code) not in self._beneficiaries:
            raise ProviderRejectedError("unknown_beneficiary", "account not found at the destination bank")
        if bal < r.amount:
            raise ProviderRejectedError("insufficient_funds", "funding balance too low")

    def _receipt(self, t: _Transfer, *, duplicate: bool = False) -> TransferReceipt:
        return TransferReceipt(t.request.reference, t.provider_id, t.state, t.request.amount, t.failure_code, duplicate)

    def _delay(self) -> None:
        if self.latency_s > 0:
            time.sleep(self.latency_s)
