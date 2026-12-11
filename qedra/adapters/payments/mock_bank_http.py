"""An HTTP front for the mock bank, so demos can run it as a separate service (spec 8.3).

It plays the payout provider an upstream MCP server or tool talks to. It has no authentication and binds to
localhost only: it moves no real money and exists for tests and demos.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from qedra.adapters.payments.mock_bank import MockBank
from qedra.adapters.payments.provider import (
    ProviderRejectedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransferReceipt,
    TransferRequest,
)
from qedra.core.models.money import Money


class TransferBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference: str = Field(min_length=1)
    amount_minor: int
    currency: str
    account_number: str
    bank_code: str = "000"
    narration: str = ""


def _receipt(r: TransferReceipt) -> dict[str, Any]:
    return {
        "reference": r.reference,
        "provider_id": r.provider_id,
        "state": r.state.value,
        "amount": str(r.amount),
        "failure_code": r.failure_code,
        "duplicate": r.duplicate,
    }


def create_bank_app(bank: MockBank) -> FastAPI:
    app = FastAPI(title="QEDRA mock bank", docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/transfers")
    def transfer(body: TransferBody) -> JSONResponse:
        req = TransferRequest(
            body.reference,
            Money.from_minor(body.amount_minor, body.currency),
            body.account_number,
            body.bank_code,
            body.narration,
        )
        try:
            return JSONResponse(_receipt(bank.initiate_transfer(req)))
        except ProviderRejectedError as e:
            return JSONResponse({"error": e.code}, status_code=422)
        except ProviderTimeoutError:
            return JSONResponse({"error": "timeout"}, status_code=504)
        except ProviderUnavailableError:
            return JSONResponse({"error": "unavailable"}, status_code=503)

    @app.get("/transfers/{reference}")
    def status(reference: str) -> JSONResponse:
        try:
            return JSONResponse(_receipt(bank.transfer_status(reference)))
        except ProviderRejectedError as e:
            return JSONResponse({"error": e.code}, status_code=404)

    @app.get("/ledger")
    def ledger() -> dict[str, Any]:
        return {
            "balances": {k: str(v) for k, v in bank.balances.items()},
            "executed": [
                {"reference": r.reference, "amount": str(r.amount), "to": r.account_number} for r in bank.executed()
            ],
        }

    return app
