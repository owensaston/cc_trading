from pytest import CaptureFixture

from quant.worker.main import run


def test_worker_entry_point_validates_configuration(capsys: CaptureFixture[str]) -> None:
    run()

    # Structlog's PrintLogger writes to stderr after configuration.
    captured = capsys.readouterr()
    assert "worker_configuration_valid" in captured.err
