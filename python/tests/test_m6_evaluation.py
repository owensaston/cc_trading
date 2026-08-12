"""M6.2 deterministic evaluation, worker persistence, and API submission tests."""

import asyncio
import hashlib
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from httpx import ASGITransport, AsyncClient

from quant.api.main import create_app
from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.control.security import hash_password
from quant.evaluation.service import (
    EvaluationPolicy,
    EvaluationRunInput,
    EvaluationService,
)
from quant.worker.service import WorkerService


def _run(experiment_id: str, role: str, version_id: str) -> EvaluationRunInput:
    dates = tuple(date(2024, 1, 2) + timedelta(days=index) for index in range(61))
    equity = tuple(
        Decimal("1.0000000000") + Decimal(index) / Decimal("1000") for index in range(61)
    )
    return EvaluationRunInput(
        experiment_id=experiment_id,
        strategy_version_id=version_id,
        role=role,  # type: ignore[arg-type]
        data_snapshot_id="snapshot-1",
        benchmark_instrument_id="benchmark",
        deterministic_result_hash=hashlib.sha256(experiment_id.encode()).hexdigest(),
        dates=dates,
        equity_values=equity,
    )


def test_evaluation_service_emits_decimal_metrics_and_unknown_gates() -> None:
    version_id = "version-1"
    result = EvaluationService().evaluate(
        "evaluation-1",
        version_id,
        EvaluationPolicy(policy_version="evaluation_policy_v1"),
        (
            _run("train", "train", version_id),
            _run("validation", "validation", version_id),
            _run("test", "test", version_id),
            _run("walk", "walk_forward", version_id),
        ),
    )
    assert result.verdict == "RESEARCH"
    assert result.metrics["aggregate"]["total_return"] == "0.0600000000"
    assert result.metrics["correlation"]["matrix"]["test"]["validation"] == "1.0000000000"
    assert any(
        gate["code"] == "cost_stress_drawdown_delta" and gate["passed"] is None
        for gate in result.gates
    )
    assert result.model_dump(mode="json")["score"] is not None


def _write_curve(path: Path, experiment_id: str) -> str:
    path.mkdir(parents=True)
    rows = [
        {
            "trade_date": date(2024, 1, 2) + timedelta(days=index),
            "strategy_equity": Decimal("1.0000000000") + Decimal(index) / Decimal("1000"),
        }
        for index in range(61)
    ]
    schema = pa.schema(
        [
            pa.field("trade_date", pa.date32(), nullable=False),
            pa.field("strategy_equity", pa.decimal128(20, 10), nullable=False),
        ]
    )
    curve = path / "presentation" / "equity_curve.parquet"
    curve.parent.mkdir()
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), curve)
    return hashlib.sha256(curve.read_bytes()).hexdigest()


def test_evaluation_worker_reads_verified_curve_and_persists_report(tmp_path: Path) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    strategy = repository.create_strategy(owner, "M6 Eval", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "a" * 64, {"type": "object"}, {}
    )
    version_id = version["strategy_version_id"]
    runs: list[dict[str, str]] = []
    for index, role in enumerate(("train", "validation", "test", "walk_forward")):
        experiment_id = f"exp-{index:024d}"
        experiment_path = tmp_path / "artifacts" / "experiments" / experiment_id
        curve_hash = _write_curve(experiment_path, experiment_id)
        task, _ = repository.submit_task(owner, "backtest", f"backtest-{index}", {})
        repository.save_experiment(
            task["task_id"],
            version_id,
            "snapshot-1",
            "benchmark",
            {"experiment_id": experiment_id, "deterministic_result_hash": "b" * 64, "metrics": {}},
            f"experiments/{experiment_id}",
            {
                "files": [
                    {"relative_path": "presentation/equity_curve.parquet", "sha256": curve_hash}
                ]
            },
            [],
        )
        runs.append({"experiment_id": experiment_id, "role": role})
    task, _ = repository.submit_task(
        owner,
        "evaluation",
        "evaluation-request",
        {
            "evaluation_id": "evaluation-1",
            "strategy_version_id": version_id,
            "policy_version": "evaluation_policy_v1",
            "runs": runs,
            "parameters": {},
        },
    )
    service = WorkerService(
        Settings(environment="test", artifact_root=tmp_path / "artifacts"), repository
    )
    assert service.run_once() is True
    evaluation = repository.get_evaluation(owner, "evaluation-1")
    assert evaluation is not None and evaluation["verdict"] == "RESEARCH"
    assert len(evaluation["runs"]) == 4
    lifecycle = repository.get_strategy_lifecycle(owner, version_id)
    assert lifecycle is not None and lifecycle["latest_evaluation_id"] == "evaluation-1"
    assert (tmp_path / "artifacts" / "evaluations" / "evaluation-1" / "report.json").is_file()
    completed = repository.get_task(owner, task["task_id"])
    assert completed is not None and completed["status"] == "completed"


def test_evaluation_api_submission_is_idempotent() -> None:
    async def scenario() -> None:
        repository = InMemoryControlRepository()
        owner = repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        strategy = repository.create_strategy(owner, "M6 API Eval", "fixture")
        version = repository.create_strategy_version(
            owner, strategy["strategy_id"], "source", "c" * 64, {"type": "object"}, {}
        )
        experiment_task, _ = repository.submit_task(owner, "backtest", "api-backtest", {})
        repository.save_experiment(
            experiment_task["task_id"],
            version["strategy_version_id"],
            "snapshot-1",
            "benchmark",
            {"experiment_id": "exp-api", "deterministic_result_hash": "d" * 64, "metrics": {}},
            "experiments/exp-api",
            {},
            [],
        )
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "correct horse battery staple"},
            )
            headers = {
                "X-CSRF-Token": client.cookies.get("quant_csrf") or "",
                "Idempotency-Key": "evaluation-api-1",
            }
            url = f"/api/v1/strategy-versions/{version['strategy_version_id']}/evaluations"
            payload = {
                "policy_version": "evaluation_policy_v1",
                "runs": [{"experiment_id": "exp-api", "role": "test"}],
            }
            first = await client.post(url, headers=headers, json=payload)
            repeated = await client.post(url, headers=headers, json=payload)
            assert login.status_code == 200
            assert first.status_code == repeated.status_code == 202
            assert repeated.json()["reused"] is True
            assert repeated.json()["task_id"] == first.json()["task_id"]

    asyncio.run(scenario())
