from pytest import CaptureFixture, MonkeyPatch

from quant.worker.main import run


def test_worker_entry_point_starts_service(
    capsys: CaptureFixture[str], monkeypatch: MonkeyPatch
) -> None:
    called: list[bool] = []
    monkeypatch.setattr(
        "quant.worker.main.WorkerService.run_forever", lambda _: called.append(True)
    )

    run()

    captured = capsys.readouterr()
    assert "worker_started" in captured.err
    assert called == [True]
