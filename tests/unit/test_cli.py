from typer.testing import CliRunner

from qedra import __version__
from qedra.cli import app


def test_version_subcommand() -> None:
    r = CliRunner().invoke(app, ["version"])
    assert r.exit_code == 0
    assert r.stdout.strip() == __version__
