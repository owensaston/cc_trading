"""M5 experiment archive worker flows."""

import json
from pathlib import Path

from pytest import MonkeyPatch

from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.data.storage import sha256_file
from quant.worker.service import WorkerService


def _experiment_directory(artifact_root: Path, experiment_id: str) -> Path:
    directory = artifact_root / "experiments" / experiment_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "request.json").write_text(json.dumps({"request_schema_version": "1.1"}),
                                            encoding="utf-8")
    (directory / "results.json").write_text("{}", encoding="utf-8")
    manifest = {
        "experiment_manifest_version": "1.1",
        "files": [
            {"relative_path": "request.json", "sha256": sha256_file(directory / "request.json")},
            {"relative_path": "results.json", "sha256": sha256_file(directory / "results.json")},
        ],
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def _completed_experiment(
    repository: InMemoryControlRepository, owner: str, artifact_root: Path,
) -> dict[str, object]:
    strategy = repository.create_strategy(owner, "SMA", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "b" * 64, {"type": "object"}, {}
    )
    backtest, _ = repository.submit_task(owner, "backtest", "original-backtest", {
        "strategy_version_id": version["strategy_version_id"], "parameters": {},
    })
    experiment_id = "exp-" + "c" * 24
    _experiment_directory(artifact_root, experiment_id)
    return repository.save_experiment(
        backtest["task_id"], version["strategy_version_id"], "snapshot-1", "510300.SSE",
        {"experiment_id": experiment_id, "deterministic_result_hash": "a" * 64, "metrics": {}},
        f"experiments/{experiment_id}", {}, [],
    )


def _archive_task(
    repository: InMemoryControlRepository, owner: str, experiment: dict[str, object]
) -> dict[str, object]:
    task, _ = repository.submit_task(owner, "archive", "archive-request", {
        "experiment_id": experiment["experiment_id"],
    })
    return task


def test_archive_copies_verified_files_to_nas(tmp_path: Path) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    artifact_root = tmp_path / "artifacts"
    nas_root = tmp_path / "nas"
    experiment = _completed_experiment(repository, owner, artifact_root)
    task = _archive_task(repository, owner, experiment)
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=artifact_root, nas_archive_root=nas_root)

    assert WorkerService(settings, repository).run_once() is True
    completed = repository.get_task(owner, task["task_id"])
    assert completed is not None and completed["status"] == "completed", completed["error"]
    attempts = repository.list_archive_attempts(experiment["experiment_id"])
    assert len(attempts) == 1 and attempts[0]["status"] == "archived"
    archived = nas_root / "experiments" / experiment["experiment_id"]
    assert (archived / "request.json").is_file()
    assert sha256_file(archived / "results.json") == sha256_file(
        artifact_root / "experiments" / experiment["experiment_id"] / "results.json"
    )
    assert repository.latest_archive_attempt(experiment["experiment_id"]) == attempts[0]


def test_archive_without_configured_root_fails(tmp_path: Path) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    experiment = _completed_experiment(repository, owner, tmp_path / "artifacts")
    task = _archive_task(repository, owner, experiment)
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts", nas_archive_root=None)

    assert WorkerService(settings, repository).run_once() is True
    failed = repository.get_task(owner, task["task_id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["error"]["code"] == "ARCHIVE_ROOT_UNAVAILABLE"


def test_archive_rejects_existing_target(tmp_path: Path) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    artifact_root = tmp_path / "artifacts"
    nas_root = tmp_path / "nas"
    experiment = _completed_experiment(repository, owner, artifact_root)
    (nas_root / "experiments" / experiment["experiment_id"]).mkdir(parents=True)
    task = _archive_task(repository, owner, experiment)
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=artifact_root, nas_archive_root=nas_root)

    assert WorkerService(settings, repository).run_once() is True
    failed = repository.get_task(owner, task["task_id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["error"]["code"] == "ARCHIVE_ALREADY_EXISTS"
    attempts = repository.list_archive_attempts(experiment["experiment_id"])
    assert len(attempts) == 1 and attempts[0]["status"] == "failed"


def test_archive_verifies_every_copied_file(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    artifact_root = tmp_path / "artifacts"
    experiment = _completed_experiment(repository, owner, artifact_root)
    directory = artifact_root / "experiments" / experiment["experiment_id"]
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    tampered = [{
        "relative_path": "request.json", "sha256": "0" * 64,
    }] + [item for item in manifest["files"] if item["relative_path"] != "request.json"]
    (directory / "manifest.json").write_text(
        json.dumps({**manifest, "files": tampered}), encoding="utf-8"
    )
    task = _archive_task(repository, owner, experiment)
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=artifact_root, nas_archive_root=tmp_path / "nas")

    assert WorkerService(settings, repository).run_once() is True
    failed = repository.get_task(owner, task["task_id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["error"]["code"] == "ARCHIVE_VERIFICATION_FAILED"
    assert repository.list_archive_attempts(experiment["experiment_id"])[0]["status"] == "failed"


def test_archive_fails_for_missing_experiment(tmp_path: Path) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    task, _ = repository.submit_task(owner, "archive", "archive-request", {
        "experiment_id": "exp-" + "d" * 24,
    })
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts",
                        nas_archive_root=tmp_path / "nas")

    assert WorkerService(settings, repository).run_once() is True
    failed = repository.get_task(owner, task["task_id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["error"]["code"] == "EXPERIMENT_NOT_FOUND"
