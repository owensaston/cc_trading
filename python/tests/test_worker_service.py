import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from pytest import MonkeyPatch

from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.worker.service import (
    WorkerService,
    _backtest_request,
    _safe_task_path,
    build_presentation,
)


def test_worker_builds_hash_locked_benchmark_presentation(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    artifact_root = tmp_path / "artifacts"
    experiment_id = "exp-" + "a" * 24
    experiment = artifact_root / "experiments" / experiment_id
    experiment.mkdir(parents=True)
    dates = [date(2024, 1, 2), date(2024, 1, 3)]
    daily_schema = pa.schema([
        pa.field("trade_date", pa.date32(), False),
        pa.field("total_equity", pa.decimal128(20, 4), False),
    ])
    pq.write_table(pa.Table.from_pylist([
        {"trade_date": dates[0], "total_equity": Decimal("200000.0000")},
        {"trade_date": dates[1], "total_equity": Decimal("202000.0000")},
    ], schema=daily_schema), experiment / "daily_assets.parquet")
    (experiment / "manifest.json").write_text("{}", encoding="utf-8")

    bars_path = data_root / "gold" / "bars.parquet"
    bars_path.parent.mkdir(parents=True)
    bars_schema = pa.schema([
        pa.field("instrument_id", pa.string(), False),
        pa.field("trade_date", pa.date32(), False),
        pa.field("close", pa.decimal128(20, 4), False),
    ])
    pq.write_table(pa.Table.from_pylist([
        {"instrument_id": "benchmark", "trade_date": dates[0], "close": Decimal("4.0000")},
        {"instrument_id": "benchmark", "trade_date": dates[1], "close": Decimal("4.1000")},
    ], schema=bars_schema), bars_path)
    member_manifest = data_root / "manifests" / "adjusted.json"
    member_manifest.parent.mkdir(parents=True)
    member_manifest.write_text(json.dumps({"files": [{
        "relative_path": bars_path.relative_to(data_root).as_posix()
    }]}), encoding="utf-8")
    snapshot = data_root / "snapshots" / "snapshot=snapshot-1" / "manifest.json"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text(json.dumps({"members": [{
        "dataset": "adjusted_daily_bars",
        "manifest_relative_path": member_manifest.relative_to(data_root).as_posix(),
    }]}), encoding="utf-8")
    settings = Settings(environment="test", local_data_root=data_root,
                        artifact_root=artifact_root)
    manifest, artifacts = build_presentation(settings, {
        "experiment_id": experiment_id, "deterministic_result_hash": "b" * 64, "metrics": {},
    }, {"data_snapshot_id": "snapshot-1", "benchmark_instrument_id": "benchmark"})

    assert manifest["benchmark_label"] == "沪深300 ETF代理"
    assert artifacts[0]["rows"] == 2
    curve = pq.read_table(experiment / "presentation" / "equity_curve.parquet").to_pylist()
    assert curve[1]["strategy_equity"] == Decimal("1.0100000000")
    assert curve[1]["benchmark_equity"] == Decimal("1.0250000000")


def test_worker_request_is_m3_schema_and_task_path_is_scoped(tmp_path: Path) -> None:
    payload = {
        "data_snapshot_id": "snapshot", "universe": ["instrument"],
        "start_date": "2024-01-02", "end_date": "2024-01-31",
        "execution_rule_version": "cn-2024-v1", "fee_version": "cn-2024-v1",
        "slippage": {"buy": "0", "sell": "0"}, "max_participation_rate": "0.1",
        "risk_config": {}, "initial_cash": "200000.0000", "random_seed": 42,
    }
    request = _backtest_request(payload, {"source_sha256": "a" * 64})
    assert request["request_schema_version"] == "1.1"
    assert _safe_task_path(tmp_path, "task-123").is_relative_to(tmp_path)


def test_worker_claims_runner_and_indexes_completed_experiment(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    strategy = repository.create_strategy(owner, "SMA", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "a" * 64, {"type": "object"}, {}
    )
    payload = {
        "strategy_version_id": version["strategy_version_id"], "parameters": {},
        "data_snapshot_id": "snapshot", "universe": ["instrument"],
        "benchmark_instrument_id": "instrument", "start_date": "2024-01-02",
        "end_date": "2024-01-31", "execution_rule_version": "cn-2024-v1",
        "fee_version": "cn-2024-v1", "slippage": {"buy": "0", "sell": "0"},
        "max_participation_rate": "0.1", "risk_config": {},
        "initial_cash": "200000.0000", "random_seed": 42,
    }
    task, _ = repository.submit_task(owner, "backtest", "request-123", payload)
    result = {"experiment_id": "exp-123", "deterministic_result_hash": "b" * 64,
              "metrics": {}}

    class FakeStdout:
        def __init__(self, process: "FakeProcess") -> None:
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
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.stdout = FakeStdout(self)
            self.stderr = None
            self.pid = 1

        def poll(self) -> int | None:
            return self.returncode

    monkeypatch.setattr(
        "quant.worker.service.subprocess.Popen", lambda *args, **kwargs: FakeProcess()
    )
    monkeypatch.setattr("quant.worker.service.build_presentation", lambda *args: ({}, []))
    monkeypatch.setattr("quant.worker.service.capture", lambda: {
        "engine_version": "0.1.0", "producer_git_sha": "test",
        "producer_code_hash": "test", "environment_lock_sha256": "test",
    })
    settings = Settings(environment="test", local_data_root=tmp_path / "data",
                        artifact_root=tmp_path / "artifacts")
    assert WorkerService(settings, repository).run_once() is True
    completed = repository.get_task(owner, task["task_id"])
    assert completed is not None and completed["status"] == "completed"


def test_worker_fails_when_strategy_version_disappears(tmp_path: Path) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    task, _ = repository.submit_task(owner, "backtest", "request-123", {
        "strategy_version_id": "missing", "parameters": {},
    })
    service = WorkerService(Settings(environment="test", artifact_root=tmp_path), repository)
    assert service.run_once() is True
    failed = repository.get_task(owner, task["task_id"])
    assert failed is not None and failed["status"] == "failed"
