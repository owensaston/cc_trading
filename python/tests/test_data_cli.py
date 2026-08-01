from typer.testing import CliRunner

from quant.data.cli import app


def test_data_cli_help_builds_all_commands() -> None:
    result = CliRunner().invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "smoke-akshare" in result.stdout
    assert "derive-adjusted" in result.stdout
    assert "register-m3-fixture" in result.stdout


def test_fixture_registration_requires_explicit_acknowledgement() -> None:
    result = CliRunner().invoke(
        app, ["register-m3-fixture", "--data-root", ".tools/fixtures/m3/generated"]
    )

    assert result.exit_code != 0
    assert "confirm-engineering-fixture" in result.output


def test_data_cli_rejects_invalid_iso_date_before_network_or_database() -> None:
    result = CliRunner().invoke(
        app,
        [
            "ingest",
            "--dataset",
            "trade_calendar",
            "--start-date",
            "2024/01/02",
            "--end-date",
            "2024-01-31",
        ],
    )

    assert result.exit_code != 0
    assert "YYYY-MM-DD" in result.output
