from typer.testing import CliRunner

from quant.auth.cli import app


def test_auth_cli_exposes_bootstrap_admin_as_a_subcommand() -> None:
    result = CliRunner().invoke(app, ["bootstrap-admin", "--help"])

    assert result.exit_code == 0
    assert "Local administrator name" in result.stdout
