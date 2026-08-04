"""M5 experiment replay worker flows with a scripted child runner."""

import json
from pathlib import Path

from pytest import MonkeyPatch

from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.worker.service import WorkerService

REQUEST = {
    "request_schema_version": "1.1",
    "data_snapshot_id": "snapshot-1",
    "strategy_snapshot": {"name": "sma_20_60", "version": "1.0"},
    "universe": ["510300.SSE"], "start_date": "2024-01-02", "end_date": "2024-04-29",
    "execution_rule_version": "cn-2024-v1", "fee_version": "cn-2024-v1",
    "slippage": {"buy": "0.0000000000", "sell": "0.0000000000"},
    "max_participation_rate": "0.1000000000", "risk_config": {},
    "initial_cash": "200000.0000", "random_seed": 42,
}


class FakeStdout:
    def __init__(self, process: "FakeProcess", result: dict[str, object]) -> None:
        self.process = process
        self.lines = [
            json.dumps({"event": "runner.started", "payload": {
                "phase": "running", "progress": 5}}) + "\n",
            json.dumps({"event": "runner.completed", "payload": {
                "phase": "finalizing", "progress": 90, "result": result}}) + "\n",
        ]

    def __iter__(self) -> "FakeStdout":
        return self

    def __next__(self) -> str:
        if not self.lines:
            self.process.returncode = 0
            raise StopIteration
        return self.lines.pop(0)


class FakeProcess:
    def __init__(self, result: dict[str, object]) -> None:
        self.returncode: int | None = None
        self.stdout = FakeStdout(self, result)
        self.stderr = None
        self.pid = 1

    def poll(self) -> int | None:
        return self.returncode


class FakeNative:
    def verify_experiment_json(self, artifact_root: str, experiment_id: str) -> str:
        return json.dumps({"experiment_id": experiment_id, "valid": True, "errors": []})


def _install_fakes(
    monkeypatch: MonkeyPatch, result: dict[str, object], native: object | None = None
) -> dict[str, object]:
    runner_input: dict[str, object] = {}

    class RecordingPopen:
        def __new__(cls, *args: object, **kwargs: object) -> FakeProcess:
            command = args[0]
            assert isinstance(command, list)
            runner_input.clear()
            runner_input.update(json.loads(Path(str(command[-1])).read_text(encoding="utf-8")))
            return FakeProcess(result)

    monkeypatch.setattr(
        "quant.worker.service.subprocess.Popen",
        lambda *args, **kwargs: RecordingPopen(*args, **kwargs),
    )
    monkeypatch.setattr(
        "quant.worker.service.importlib.import_module",
        lambda name: FakeNative() if native is None else native,
    )
    return runner_input


def _completed_experiment(
    repository: InMemoryControlRepository, owner: str, *, hash_value: str = "a" * 64,
    request: dict[str, object] | None = None, artifact_root: Path | None = None,
) -> dict[str, object]:
    strategy = repository.create_strategy(owner, "SMA", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "b" * 64, {"type": "object"}, {}
    )
    backtest, _ = repository.submit_task(owner, "backtest", "original-backtest", {
        "strategy_version_id": version["strategy_version_id"], "parameters": {"window": 20},
    })
    experiment = repository.save_experiment(
        backtest["task_id"], version["strategy_version_id"], "snapshot-1", "510300.SSE",
        {"experiment_id": "exp-" + "c" * 24, "deterministic_result_hash": hash_value,
         "metrics": {}},
        "experiments/exp-" + "c" * 24, {}, [], provenance={
            "engine_version": "0.1.0", "producer_git_sha": "test",
            "producer_code_hash": "test", "environment_lock_sha256": "test",
        },
    )
    if request is not None:
        directory = artifact_root / experiment["artifact_relative_path"]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "request.json").write_text(json.dumps(request), encoding="utf-8")
    return experiment


def test_replay_records_matching_hash_and_isolates_artifact_root(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    expected = "a" * 64
    experiment = _completed_experiment(
        repository, owner, hash_value=expected, request=REQUEST,
        artifact_root=tmp_path / "artifacts",
    )
    task, _ = repository.submit_task(owner, "replay", "replay-request", {
        "experiment_id": experiment["experiment_id"],
    })
    runner_input = _install_fakes(monkeypatch, {
        "experiment_id": experiment["experiment_id"],
        "deterministic_result_hash": expected, "metrics": {},
    })
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts")

    assert WorkerService(settings, repository).run_once() is True
    completed = repository.get_task(owner, task["task_id"])
    assert completed is not None and completed["status"] == "completed", completed["error"]
    replays = repository.list_experiment_replays(experiment["experiment_id"])
    assert len(replays) == 1
    assert replays[0]["hash_matched"] is True
    assert replays[0]["expected_hash"] == expected
    assert replays[0]["replay_hash"] == expected
    assert runner_input["artifact_root"] == str(
        settings.artifact_root / "replays" / task["task_id"]
    )
    assert runner_input["request"] == REQUEST


def test_replay_records_hash_mismatch_without_failing_task(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    experiment = _completed_experiment(
        repository, owner, hash_value="a" * 64, request=REQUEST,
        artifact_root=tmp_path / "artifacts",
    )
    task, _ = repository.submit_task(owner, "replay", "replay-request", {
        "experiment_id": experiment["experiment_id"],
    })
    _install_fakes(monkeypatch, {
        "experiment_id": experiment["experiment_id"],
        "deterministic_result_hash": "b" * 64, "metrics": {},
    })
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts")

    assert WorkerService(settings, repository).run_once() is True
    completed = repository.get_task(owner, task["task_id"])
    assert completed is not None and completed["status"] == "completed"
    replay = repository.list_experiment_replays(experiment["experiment_id"])[0]
    assert replay["hash_matched"] is False
    assert replay["expected_hash"] == "a" * 64
    assert replay["replay_hash"] == "b" * 64


def test_replay_fails_when_artifacts_do_not_verify(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    experiment = _completed_experiment(
        repository, owner, request=REQUEST, artifact_root=tmp_path / "artifacts"
    )
    task, _ = repository.submit_task(owner, "replay", "replay-request", {
        "experiment_id": experiment["experiment_id"],
    })
    _install_fakes(monkeypatch, {"deterministic_result_hash": "a" * 64, "metrics": {}})

    class InvalidNative(FakeNative):
        def verify_experiment_json(self, artifact_root: str, experiment_id: str) -> str:
            return json.dumps({"experiment_id": experiment_id, "valid": False,
                               "errors": ["hash:results.json"]})

    monkeypatch.setattr(
        "quant.worker.service.importlib.import_module", lambda name: InvalidNative()
    )
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts")

    assert WorkerService(settings, repository).run_once() is True
    failed = repository.get_task(owner, task["task_id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["error"]["code"] == "REPLAY_ARTIFACT_INTEGRITY_FAILED"
    assert repository.list_experiment_replays(experiment["experiment_id"]) == []


def test_replay_requires_immutable_strategy_source_for_controlled_python(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    request = {**REQUEST, "strategy_snapshot": {"name": "controlled_python", "version": "b" * 64}}
    experiment = _completed_experiment(
        repository, owner, request=request, artifact_root=tmp_path / "artifacts"
    )
    task, _ = repository.submit_task(owner, "replay", "replay-request", {
        "experiment_id": experiment["experiment_id"],
    })
    runner_input = _install_fakes(monkeypatch, {
        "experiment_id": experiment["experiment_id"],
        "deterministic_result_hash": "a" * 64, "metrics": {},
    })
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts")

    assert WorkerService(settings, repository).run_once() is True
    completed = repository.get_task(owner, task["task_id"])
    assert completed is not None and completed["status"] == "completed", completed["error"]
    assert runner_input["source"] == "source"
    assert runner_input["parameters"] == {"window": 20}
    assert repository.get_strategy_version(
        owner, experiment["strategy_version_id"]
    ) is not None


def test_replay_fails_for_missing_or_unfinished_experiment(tmp_path: Path) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    missing_task, _ = repository.submit_task(owner, "replay", "replay-missing", {
        "experiment_id": "exp-" + "d" * 24,
    })
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts")
    assert WorkerService(settings, repository).run_once() is True
    failed = repository.get_task(owner, missing_task["task_id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["error"]["code"] == "EXPERIMENT_NOT_FOUND"

