"""QEDRA command-line interface. Commands are added milestone by milestone; none is stubbed with fake output."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from qedra import __version__
from qedra.adapters.payments.mock_bank import MockBank
from qedra.adapters.payments.mock_bank_http import create_bank_app
from qedra.adapters.payments.serve import build, describe
from qedra.core.models.money import Money

app = typer.Typer(no_args_is_help=True, add_completion=False)
guard = typer.Typer(no_args_is_help=True, help="Guard: pre-execution firewall for agents that move money.")
mockbank = typer.Typer(no_args_is_help=True, help="The mock bank used by tests and demos (no real money).")
app.add_typer(guard, name="guard")
app.add_typer(mockbank, name="mock-bank")


@app.callback()
def main() -> None:
    """QEDRA: can this action move money in a way it never should?"""


@app.command()
def version() -> None:
    """Print the QEDRA version."""
    typer.echo(__version__)


@guard.command("serve")
def guard_serve(
    config: Annotated[Path, typer.Option("--config", "-c", exists=True, dir_okay=False, help="Guard config (JSON)")],
    host: Annotated[str, typer.Option(help="Address to bind; keep it local unless behind TLS")] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8787,
) -> None:
    """Run the Guard HTTP gateway (decisions for the MCP proxy, the SDKs and REST tool calls)."""
    api, service = build(config)
    typer.echo(f"qedra guard: policies {json.dumps(describe(service))}", err=True)
    uvicorn.run(api, host=host, port=port, log_level="warning")


@mockbank.command("serve")
def mock_bank_serve(
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8788,
    balance: Annotated[list[str] | None, typer.Option(help="CODE=major units of funding, repeatable")] = None,
    beneficiary: Annotated[list[str] | None, typer.Option(help="account_number=name, repeatable")] = None,
) -> None:
    """Run the mock bank over HTTP (localhost only; for demos)."""
    pairs = [b.split("=", 1) for b in (balance or ["NGN=100000000"])]
    bank = MockBank(balances={c: Money.of(v, c) for c, v in pairs})
    for b in beneficiary or []:
        acct, name = b.split("=", 1)
        bank.register_beneficiary(acct, "000", name)
    uvicorn.run(create_bank_app(bank), host=host, port=port, log_level="warning")


if __name__ == "__main__":
    app()
