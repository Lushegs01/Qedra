"""QEDRA command-line interface. Commands are added milestone by milestone; none is stubbed with fake output."""

from __future__ import annotations

import typer

from qedra import __version__

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def main() -> None:
    """QEDRA: can this action move money in a way it never should?"""


@app.command()
def version() -> None:
    """Print the QEDRA version."""
    typer.echo(__version__)


if __name__ == "__main__":
    app()
