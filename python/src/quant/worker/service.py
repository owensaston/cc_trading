"""Durable PostgreSQL task worker and experiment presentation finalizer."""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from contextlib import suppress
from ctypes import wintypes
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, cast

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from uuid6 import uuid7

from quant.backtest.api import TargetPortfolio, TargetPosition
from quant.config import Settings
from quant.control.lifecycle import StrategyLifecycleStatus
from quant.control.repository import (
    InMemoryControlRepository,
    SqlControlRepository,
    canonical_hash,
    utcnow,
)
from quant.data.storage import sha256_file
from quant.evaluation.service import (
    EvaluationPolicy,
    EvaluationRole,
    EvaluationRunInput,
    EvaluationService,
)
from quant.portfolio import StrategySleeve, allocate_fixed_weight
from quant.provenance import capture
from quant.version import __version__


class _WindowsJob:  # pragma: no cover - exercised by the Windows integration gate
    def __init__(self, process_id: int, memory_limit_mb: int) -> None:
        self.handle: int | None = None
        if os.name != "nt":
            return

        class IoCounters(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_uint64)
                for name in (
                    "ReadOperationCount",
                    "WriteOperationCount",
                    "OtherOperationCount",
                    "ReadTransferCount",
                    "WriteTransferCount",
                    "OtherTransferCount",
                )
            ]

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        info = ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = 0x2000 | 0x100
        info.ProcessMemoryLimit = memory_limit_mb * 1024 * 1024
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel.CloseHandle(job)
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        process = kernel.OpenProcess(0x0001 | 0x0100 | 0x1000, False, process_id)
        if not process or not kernel.AssignProcessToJobObject(job, process):
            if process:
                kernel.CloseHandle(process)
            kernel.CloseHandle(job)
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
        kernel.CloseHandle(process)
        self.handle = int(job)

    def close(self) -> None:
        if self.handle is not None:
            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(self.handle)
            self.handle = None

    def __del__(self) -> None:
        self.close()


def _safe_task_path(root: Path, task_id: str) -> Path:
    if not task_id or any(
        character not in "0123456789abcdefghijklmnopqrstuvwxyz-" for character in task_id
    ):
        raise ValueError("Invalid task id.")
    path = (root / "staging" / "tasks" / task_id).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Unsafe task path.")
    return path


def _backtest_request(payload: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
    return {
        "request_schema_version": "1.1",
        "data_snapshot_id": payload["data_snapshot_id"],
        "strategy_snapshot": {"name": "controlled_python", "version": version["source_sha256"]},
        "universe": payload["universe"],
        "start_date": payload["start_date"],
        "end_date": payload["end_date"],
        "execution_rule_version": payload["execution_rule_version"],
        "fee_version": payload["fee_version"],
        "slippage": payload["slippage"],
        "max_participation_rate": payload["max_participation_rate"],
        "risk_config": payload["risk_config"],
        "initial_cash": payload["initial_cash"],
        "random_seed": payload["random_seed"],
    }


def _load_benchmark(data_root: Path, snapshot_id: str, instrument_id: str) -> pa.Table:
    snapshot_path = data_root / "snapshots" / f"snapshot={snapshot_id}" / "manifest.json"
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    member = next(
        (item for item in snapshot["members"] if item["dataset"] == "adjusted_daily_bars"), None
    )
    if member is None:
        raise ValueError("BENCHMARK_COVERAGE_INCOMPLETE")
    manifest = json.loads(
        (data_root / member["manifest_relative_path"]).read_text(encoding="utf-8")
    )
    tables = [
        pq.ParquetFile(data_root / item["relative_path"]).read() for item in manifest["files"]
    ]
    table = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
    return table.filter(pc.equal(table["instrument_id"], instrument_id)).select(
        ["trade_date", "close"]
    )


def build_presentation(
    settings: Settings, result: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    experiment_id = result["experiment_id"]
    directory = settings.artifact_root / "experiments" / experiment_id
    native_manifest_path = directory / "manifest.json"
    native_manifest_hash = sha256_file(native_manifest_path)
    daily = pq.read_table(directory / "daily_assets.parquet")
    benchmark = _load_benchmark(
        settings.local_data_root, payload["data_snapshot_id"], payload["benchmark_instrument_id"]
    )
    benchmark_by_date = {str(row["trade_date"]): row["close"] for row in benchmark.to_pylist()}
    equity_rows = daily.to_pylist()
    if not equity_rows:
        raise ValueError("BENCHMARK_COVERAGE_INCOMPLETE")
    first_equity = equity_rows[0]["total_equity"]
    first_benchmark = benchmark_by_date.get(str(equity_rows[0]["trade_date"]))
    if first_benchmark is None:
        raise ValueError("BENCHMARK_COVERAGE_INCOMPLETE")
    quantum = Decimal("0.0000000001")
    strategy_peak = benchmark_peak = Decimal(1)
    rows: list[dict[str, Any]] = []
    for item in equity_rows:
        trade_date = str(item["trade_date"])
        benchmark_close = benchmark_by_date.get(trade_date)
        if benchmark_close is None:
            raise ValueError("BENCHMARK_COVERAGE_INCOMPLETE")
        strategy_value = (item["total_equity"] / first_equity).quantize(
            quantum, rounding=ROUND_HALF_UP
        )
        benchmark_value = (benchmark_close / first_benchmark).quantize(
            quantum, rounding=ROUND_HALF_UP
        )
        strategy_peak = max(strategy_peak, strategy_value)
        benchmark_peak = max(benchmark_peak, benchmark_value)
        rows.append(
            {
                "trade_date": item["trade_date"],
                "strategy_equity": strategy_value,
                "strategy_drawdown": (strategy_value / strategy_peak - 1).quantize(
                    quantum, rounding=ROUND_HALF_UP
                ),
                "benchmark_equity": benchmark_value,
                "benchmark_drawdown": (benchmark_value / benchmark_peak - 1).quantize(
                    quantum, rounding=ROUND_HALF_UP
                ),
            }
        )
    schema = pa.schema(
        [
            pa.field("trade_date", pa.date32(), nullable=False),
            pa.field("strategy_equity", pa.decimal128(20, 10), nullable=False),
            pa.field("strategy_drawdown", pa.decimal128(20, 10), nullable=False),
            pa.field("benchmark_equity", pa.decimal128(20, 10), nullable=False),
            pa.field("benchmark_drawdown", pa.decimal128(20, 10), nullable=False),
        ]
    )
    presentation = directory / "presentation"
    presentation.mkdir(exist_ok=True)
    curve_path = presentation / "equity_curve.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), curve_path, compression="zstd")
    snapshot_manifest_path = (
        settings.local_data_root
        / "snapshots"
        / f"snapshot={payload['data_snapshot_id']}"
        / "manifest.json"
    )
    manifest = {
        "presentation_manifest_version": "1.0",
        "experiment_id": experiment_id,
        "benchmark_instrument_id": payload["benchmark_instrument_id"],
        "benchmark_label": "沪深300 ETF代理",
        "source_experiment_manifest_sha256": native_manifest_hash,
        "source_snapshot_manifest_sha256": sha256_file(snapshot_manifest_path),
        "files": [
            {
                "relative_path": "presentation/equity_curve.parquet",
                "sha256": sha256_file(curve_path),
                "row_count": len(rows),
            }
        ],
    }
    manifest_path = presentation / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    artifacts = [
        {
            "kind": "equity_curve",
            "path": "presentation/equity_curve.parquet",
            "hash": sha256_file(curve_path),
            "rows": len(rows),
            "schema_metadata": {},
        }
    ]
    return manifest, artifacts


class WorkerService:
    def __init__(
        self, settings: Settings, repository: InMemoryControlRepository | SqlControlRepository
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.worker_id = f"{os.environ.get('COMPUTERNAME', 'worker')}:{os.getpid()}"

    def run_once(self) -> bool:
        self.repository.record_worker_heartbeat(
            self.worker_id, __version__, {"concurrency": 1, "process_id": os.getpid()}
        )
        task = self.repository.claim_task(self.worker_id, self.settings.worker_lease_seconds)
        if task is None:
            return False
        if task["attempts"] > self.settings.worker_max_attempts:
            self._fail(task["task_id"], "TASK_RETRY_EXHAUSTED", "Task retry limit was exhausted.")
            return True
        task_type = task["task_type"]
        if task_type == "backtest":
            return self._run_backtest(task)
        if task_type == "replay":
            return self._run_replay(task)
        if task_type == "archive":
            return self._run_archive(task)
        if task_type == "evaluation":
            return self._run_evaluation(task)
        if task_type == "portfolio_run":
            return self._run_portfolio(task)
        self._fail(
            task["task_id"], "UNSUPPORTED_TASK_TYPE", f"Task type '{task_type}' is not supported."
        )
        return True

    def _run_portfolio(self, task: dict[str, Any]) -> bool:
        """Run a deterministic Shadow/Paper portfolio from sealed strategy targets."""
        task_id, payload = task["task_id"], task["request_payload"]
        run_id = str(__import__("uuid").uuid5(__import__("uuid").NAMESPACE_URL, f"quant:portfolio-run:{task['owner_id']}:{payload['portfolio_id']}:{task['idempotency_key']}"))
        try:
            portfolio = self.repository.get_portfolio(task["owner_id"], payload["portfolio_id"])
            version = self.repository.get_portfolio_version(task["owner_id"], payload["portfolio_version_id"])
            if portfolio is None or version is None or version["portfolio_id"] != payload["portfolio_id"]:
                raise ValueError("PORTFOLIO_VERSION_NOT_FOUND")
            self.repository.update_task(task_id, status="running", phase="loading_members", progress=10)
            self.repository.add_event(task_id, "task.running", {"phase": "loading_members", "progress": 10})
            sleeves: list[StrategySleeve] = []
            for member in version["members"]:
                strategy_version_id = member["strategy_version_id"]
                lifecycle = self.repository.get_strategy_lifecycle(task["owner_id"], strategy_version_id)
                if lifecycle is None:
                    raise ValueError("PORTFOLIO_MEMBER_STRATEGY_NOT_FOUND")
                experiments, _ = self.repository.list_experiments(task["owner_id"], limit=20, strategy_version_id=strategy_version_id, data_snapshot_id=payload["data_snapshot_id"])
                experiment = next((item for item in experiments if item["status"] == "completed"), None)
                if experiment is None:
                    sleeves.append(StrategySleeve(strategy_version_id=strategy_version_id, lifecycle_status=StrategyLifecycleStatus(lifecycle["status"]), signal_status="missing", reason="no_completed_experiment_for_snapshot"))
                    continue
                base = (self.settings.artifact_root / experiment["artifact_relative_path"]).resolve()
                path = (base / "target_portfolios.parquet").resolve()
                if not path.is_relative_to(base) or not path.is_file():
                    sleeves.append(StrategySleeve(strategy_version_id=strategy_version_id, lifecycle_status=StrategyLifecycleStatus(lifecycle["status"]), signal_status="missing", reason="target_artifact_missing"))
                    continue
                target_rows = pq.read_table(path).to_pylist()
                eligible = [row for row in target_rows if str(payload["start_date"]) <= str(row["trade_date"]) <= str(payload["end_date"])]
                latest_date = max((str(row["trade_date"]) for row in eligible), default=None)
                latest = [row for row in eligible if str(row["trade_date"]) == latest_date]
                target = TargetPortfolio(positions=tuple(TargetPosition(instrument_id=row["instrument_id"], weight=Decimal(str(row["weight"]))) for row in latest)) if latest else None
                sleeves.append(StrategySleeve(strategy_version_id=strategy_version_id, lifecycle_status=StrategyLifecycleStatus(lifecycle["status"]), signal_status="ready" if target is not None else "missing", target=target, reason="" if target is not None else "no_signal_in_window"))
            from quant.portfolio.models import PortfolioVersion
            domain_version = PortfolioVersion.model_validate(version)
            allocation = allocate_fixed_weight(domain_version, tuple(sleeves))
            allocation_rows = [item.model_dump(mode="json") | {"lifecycle_status": next((s.lifecycle_status.value for s in sleeves if s.strategy_version_id == item.strategy_version_id), "UNKNOWN")} for item in allocation.members]
            risk_events: list[dict[str, Any]] = []
            output_hash = canonical_hash({"target": allocation.target.model_dump(mode="json"), "cash_weight": str(allocation.cash_weight), "members": allocation_rows})
            self.repository.save_portfolio_run(task["owner_id"], payload["portfolio_id"], run_id, status="completed", risk_decision="accepted", block_reason=None, output_sha256=output_hash, account_reconciled=True, paper_account={"status": "paper_reconciled" if payload["mode"] == "paper" else "not_applicable", "initial_cash": "200000.0000" if payload["mode"] == "paper" else None}, allocations=allocation_rows, risk_events=risk_events)
            self.repository.update_task(task_id, status="completed", phase="completed", progress=100)
            self.repository.add_event(task_id, "task.completed", {"phase": "completed", "progress": 100, "portfolio_run_id": run_id, "output_sha256": output_hash})
        except Exception as error:
            code = getattr(error, "code", None) or (str(error) if str(error).isupper() else "PORTFOLIO_RUN_BLOCKED")
            with suppress(KeyError, ValueError):
                self.repository.save_portfolio_run(task["owner_id"], payload["portfolio_id"], run_id, status="blocked", risk_decision="blocked", block_reason=str(error), output_sha256=None, account_reconciled=False, paper_account={"status": "交易开关关闭"}, allocations=[], risk_events=[{"code": code, "decision": "blocked", "reason": str(error)}])
            self._fail(task_id, code, str(error))
        return True

    def _run_evaluation(self, task: dict[str, Any]) -> bool:
        task_id, payload = task["task_id"], task["request_payload"]
        strategy_version_id = payload["strategy_version_id"]
        if self.repository.get_strategy_version(task["owner_id"], strategy_version_id) is None:
            self._fail(task_id, "STRATEGY_VERSION_NOT_FOUND", "Strategy version is unavailable.")
            return True
        try:
            inputs: list[EvaluationRunInput] = []
            persisted_runs: list[dict[str, Any]] = []
            for item in payload["runs"]:
                experiment = self.repository.get_experiment(task["owner_id"], item["experiment_id"])
                if experiment is None:
                    raise ValueError("EVALUATION_EXPERIMENT_NOT_FOUND")
                if experiment["status"] != "completed":
                    raise ValueError("EVALUATION_EXPERIMENT_NOT_COMPLETED")
                if experiment["strategy_version_id"] != strategy_version_id:
                    raise ValueError("EVALUATION_INPUT_MISMATCH")
                run = self._evaluation_run(experiment, item["role"])
                inputs.append(run)
                persisted_runs.append(
                    {
                        "experiment_id": run.experiment_id,
                        "role": run.role,
                        "data_snapshot_id": run.data_snapshot_id,
                        "deterministic_result_hash": run.deterministic_result_hash,
                        "observations": len(run.equity_values),
                        "run_manifest": {
                            "benchmark_instrument_id": run.benchmark_instrument_id,
                            "start_date": run.start_date.isoformat() if run.start_date else None,
                            "end_date": run.end_date.isoformat() if run.end_date else None,
                            "artifact_complete": run.artifact_complete,
                        },
                    }
                )
            parameters = payload.get("parameters", {})
            risk_free_rate = Decimal(str(parameters.get("risk_free_rate", "0.000000")))
            annualization_days = int(parameters.get("annualization_days", 252))
            policy = EvaluationPolicy(policy_version=payload["policy_version"])
            result = EvaluationService().evaluate(
                payload.get("evaluation_id", task_id),
                strategy_version_id,
                policy,
                tuple(inputs),
                risk_free_rate=risk_free_rate,
                annualization_days=annualization_days,
            )
            evaluation_id = result.evaluation_id
            artifact_dir = self.settings.artifact_root / "evaluations" / evaluation_id
            artifact_dir.mkdir(parents=True, exist_ok=True)
            artifact_manifest = {
                "evaluation_artifact_version": "1.0",
                "evaluation_id": result.evaluation_id,
                "input_sha256": result.input_sha256,
                "files": ["report.json"],
            }
            (artifact_dir / "report.json").write_text(
                json.dumps(result.model_dump(mode="json"), ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            (artifact_dir / "manifest.json").write_text(
                json.dumps(artifact_manifest, ensure_ascii=False, sort_keys=True), encoding="utf-8"
            )
            self.repository.update_task(
                task_id, status="finalizing", phase="finalizing", progress=90
            )
            self.repository.save_evaluation(
                task_id, result, persisted_runs, f"evaluations/{evaluation_id}"
            )
        except Exception as error:
            code = str(error) if str(error).isupper() else "EVALUATION_FAILED"
            self._fail(task_id, code, str(error))
        return True

    def _evaluation_run(self, experiment: dict[str, Any], role: str) -> EvaluationRunInput:
        relative_path = str(experiment["artifact_relative_path"])
        base = (self.settings.artifact_root / relative_path).resolve()
        curve_path = (base / "presentation" / "equity_curve.parquet").resolve()
        if not curve_path.is_relative_to(base) or not curve_path.is_file():
            raise ValueError("EVALUATION_ARTIFACTS_MISSING")
        manifest = experiment.get("presentation_manifest") or {}
        expected = next(
            (
                item.get("sha256")
                for item in manifest.get("files", [])
                if item.get("relative_path") == "presentation/equity_curve.parquet"
            ),
            None,
        )
        if expected is None or sha256_file(curve_path) != expected:
            raise ValueError("EVALUATION_ARTIFACT_INTEGRITY_FAILED")
        rows = pq.read_table(curve_path).to_pylist()
        dates = tuple(item["trade_date"] for item in rows)
        equity = tuple(Decimal(str(item["strategy_equity"])) for item in rows)
        metrics = dict(experiment.get("metrics") or {})
        metrics.setdefault("total_return", metrics.get("cumulative_return"))
        metrics.setdefault("max_drawdown", metrics.get("maximum_drawdown"))
        metrics.setdefault("volatility", metrics.get("annualized_volatility"))
        metrics.setdefault("fees", metrics.get("total_fees"))
        return EvaluationRunInput(
            experiment_id=experiment["experiment_id"],
            strategy_version_id=experiment["strategy_version_id"],
            role=cast(EvaluationRole, role),
            data_snapshot_id=experiment["data_snapshot_id"],
            benchmark_instrument_id=experiment["benchmark_instrument_id"],
            deterministic_result_hash=experiment["deterministic_result_hash"],
            start_date=dates[0] if dates else None,
            end_date=dates[-1] if dates else None,
            dates=dates,
            equity_values=equity,
            experiment_metrics=metrics,
        )

    def _run_backtest(self, task: dict[str, Any]) -> bool:
        task_id, payload = task["task_id"], task["request_payload"]
        version = self.repository.get_strategy_version(
            task["owner_id"], payload["strategy_version_id"]
        )
        if version is None:
            self._fail(task_id, "STRATEGY_VERSION_NOT_FOUND", "Strategy version is unavailable.")
            return True
        provenance = capture()
        result = self._execute_runner(
            task,
            {
                "source": version["source"],
                "parameters": payload["parameters"],
                "request": _backtest_request(payload, version),
                "data_root": str(self.settings.local_data_root),
                "artifact_root": str(self.settings.artifact_root),
            },
        )
        if result is None:
            return True
        try:
            self.repository.update_task(
                task_id, status="finalizing", phase="finalizing", progress=90
            )
            manifest, artifacts = build_presentation(self.settings, result, payload)
            self.repository.save_experiment(
                task_id,
                payload["strategy_version_id"],
                payload["data_snapshot_id"],
                payload["benchmark_instrument_id"],
                result,
                f"experiments/{result['experiment_id']}",
                manifest,
                artifacts,
                provenance=provenance,
            )
        except Exception as error:
            self._fail(
                task_id,
                str(error) if str(error).isupper() else "EXPERIMENT_FINALIZATION_FAILED",
                str(error),
            )
        return True

    def _run_replay(self, task: dict[str, Any]) -> bool:
        task_id, payload = task["task_id"], task["request_payload"]
        experiment_id = payload["experiment_id"]
        experiment = self.repository.get_experiment(task["owner_id"], experiment_id)
        if experiment is None:
            self._fail(task_id, "EXPERIMENT_NOT_FOUND", "Experiment is unavailable.")
            return True
        if experiment["status"] != "completed":
            self._fail(
                task_id, "EXPERIMENT_NOT_COMPLETED", "Only completed experiments can be replayed."
            )
            return True
        try:
            native = importlib.import_module("quant._quant_core")
        except ImportError:
            self._fail(task_id, "NATIVE_UNAVAILABLE", "The native core extension is not available.")
            return True
        verification = json.loads(
            native.verify_experiment_json(str(self.settings.artifact_root), experiment_id)
        )
        if not verification.get("valid"):
            self._fail(
                task_id,
                "REPLAY_ARTIFACT_INTEGRITY_FAILED",
                "Experiment artifacts failed integrity verification.",
            )
            return True
        request_path = (
            self.settings.artifact_root / experiment["artifact_relative_path"] / "request.json"
        )
        request = json.loads(request_path.read_text(encoding="utf-8"))
        source, parameters = "", {}
        if request.get("strategy_snapshot", {}).get("name") == "controlled_python":
            version = self.repository.get_strategy_version(
                task["owner_id"], experiment["strategy_version_id"]
            )
            if version is None:
                self._fail(
                    task_id, "STRATEGY_VERSION_NOT_FOUND", "Strategy version is unavailable."
                )
                return True
            source = version["source"]
            original = self.repository.get_task(task["owner_id"], experiment["task_id"])
            if original is not None:
                parameters = original["request_payload"].get("parameters", {})
        replay_root = self.settings.artifact_root / "replays" / task_id
        replay_root.mkdir(parents=True, exist_ok=True)
        provenance = capture()
        result = self._execute_runner(
            task,
            {
                "source": source,
                "parameters": parameters,
                "request": request,
                "data_root": str(self.settings.local_data_root),
                "artifact_root": str(replay_root),
            },
        )
        if result is None:
            return True
        matched = result["deterministic_result_hash"] == experiment["deterministic_result_hash"]
        self.repository.record_experiment_replay(
            {
                "replay_id": str(uuid7()),
                "experiment_id": experiment_id,
                "task_id": task_id,
                "engine_version": provenance["engine_version"],
                "producer_git_sha": provenance["producer_git_sha"],
                "producer_code_hash": provenance["producer_code_hash"],
                "expected_hash": experiment["deterministic_result_hash"],
                "replay_hash": result["deterministic_result_hash"],
                "hash_matched": matched,
                "ran_at_utc": utcnow(),
                "details": {"replay_artifact_root": f"replays/{task_id}"},
            }
        )
        self.repository.update_task(task_id, status="completed", phase="completed", progress=100)
        self.repository.add_event(
            task_id,
            "task.completed",
            {
                "phase": "completed",
                "progress": 100,
                "experiment_id": experiment_id,
                "hash_matched": matched,
            },
        )
        return True

    def _run_archive(self, task: dict[str, Any]) -> bool:
        task_id, payload = task["task_id"], task["request_payload"]
        experiment_id = payload["experiment_id"]
        experiment = self.repository.get_experiment(task["owner_id"], experiment_id)
        if experiment is None:
            self._fail(task_id, "EXPERIMENT_NOT_FOUND", "Experiment is unavailable.")
            return True
        if experiment["status"] != "completed":
            self._fail(
                task_id, "EXPERIMENT_NOT_COMPLETED", "Only completed experiments can be archived."
            )
            return True
        nas_root = self.settings.nas_archive_root
        if nas_root is None:
            self._fail(task_id, "ARCHIVE_ROOT_UNAVAILABLE", "The archive root is not configured.")
            return True
        source = self.settings.artifact_root / experiment["artifact_relative_path"]
        if not source.is_dir():
            self._fail(
                task_id, "EXPERIMENT_ARTIFACTS_MISSING", "Experiment artifacts are unavailable."
            )
            return True
        current = self.repository.get_task(task["owner_id"], task_id)
        if current and current["cancel_requested"]:
            self.repository.update_task(task_id, status="cancelled", phase="cancelled")
            self.repository.add_event(
                task_id, "task.cancelled", {"phase": "cancelled", "progress": current["progress"]}
            )
            return True
        self.repository.update_task(task_id, status="running", phase="running", progress=10)
        self.repository.add_event(task_id, "task.running", {"phase": "running", "progress": 10})
        target = nas_root / "experiments" / experiment_id
        staging = nas_root / "staging" / task_id
        details: dict[str, Any] = {}
        try:
            if target.exists():
                raise ValueError("ARCHIVE_ALREADY_EXISTS")
            if staging.exists():
                shutil.rmtree(staging)
            shutil.copytree(source, staging)
            manifest = json.loads((staging / "manifest.json").read_text(encoding="utf-8"))
            files = list(manifest.get("files", []))
            for item in files:
                if sha256_file(staging / item["relative_path"]) != item["sha256"]:
                    raise ValueError("ARCHIVE_VERIFICATION_FAILED")
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, target)
            details = {"files": len(files)}
            self.repository.record_archive_attempt(experiment_id, str(target), "archived", details)
            self.repository.update_task(
                task_id, status="completed", phase="completed", progress=100
            )
            self.repository.add_event(
                task_id,
                "task.completed",
                {
                    "phase": "completed",
                    "progress": 100,
                    "experiment_id": experiment_id,
                },
            )
        except Exception as error:
            code = str(error) if str(error).isupper() else "ARCHIVE_FAILED"
            details["error"] = str(error)
            self.repository.record_archive_attempt(experiment_id, str(target), "failed", details)
            self._fail(task_id, code, str(error))
        return True

    def _execute_runner(
        self, task: dict[str, Any], runner_input: dict[str, Any]
    ) -> dict[str, Any] | None:
        task_id = task["task_id"]
        staging = _safe_task_path(self.settings.artifact_root, task_id)
        staging.mkdir(parents=True, exist_ok=True)
        runner_input_path = staging / "runner-input.json"
        runner_input_path.write_text(json.dumps(runner_input, default=str), encoding="utf-8")
        self.repository.update_task(task_id, status="running", phase="running", progress=5)
        self.repository.add_event(task_id, "task.running", {"phase": "running", "progress": 5})
        process = subprocess.Popen(
            [sys.executable, "-m", "quant.worker.runner", str(runner_input_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
        job: Any = None
        try:
            job = (
                _WindowsJob(process.pid, self.settings.task_memory_limit_mb)
                if self.settings.environment != "test"
                else None
            )
        except Exception:
            self._terminate(process)
            self._fail(
                task_id,
                "PROCESS_LIMIT_SETUP_FAILED",
                "Worker could not constrain the strategy process.",
            )
            return None
        started = time.monotonic()
        result: dict[str, Any] | None = None
        runner_error: dict[str, Any] | None = None
        output: queue.Queue[str | None] = queue.Queue()
        stdout = process.stdout
        assert stdout is not None

        def read_output() -> None:
            for output_line in stdout:
                output.put(output_line)
            output.put(None)

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        next_heartbeat = started + self.settings.worker_heartbeat_seconds
        reader_finished = False
        while process.poll() is None or not reader_finished:
            if time.monotonic() - started > self.settings.task_timeout_seconds:
                self._terminate(process)
                self._fail(task_id, "TASK_TIMEOUT", "Backtest exceeded its execution deadline.")
                return None
            if time.monotonic() >= next_heartbeat:
                if not self.repository.heartbeat_task(
                    task_id, self.worker_id, self.settings.worker_lease_seconds
                ):
                    self._terminate(process)
                    self._fail(task_id, "TASK_LEASE_LOST", "Worker lost its task lease.")
                    return None
                next_heartbeat = time.monotonic() + self.settings.worker_heartbeat_seconds
            current = self.repository.get_task(task["owner_id"], task_id)
            if current and current["cancel_requested"]:
                self._terminate(process)
                self.repository.update_task(task_id, status="cancelled", phase="cancelled")
                self.repository.add_event(
                    task_id,
                    "task.cancelled",
                    {"phase": "cancelled", "progress": current["progress"]},
                )
                return None
            try:
                line = output.get(timeout=0.25)
            except queue.Empty:
                continue
            if line is None:
                reader_finished = True
                continue
            event = json.loads(line)
            event_payload = event["payload"]
            if event["event"] == "runner.completed":
                result = event_payload["result"]
            elif event["event"] == "runner.failed":
                runner_error = event_payload
            progress = int(event_payload.get("progress", 50))
            self.repository.update_task(
                task_id, phase=event_payload.get("phase", "running"), progress=progress
            )
            self.repository.add_event(task_id, event["event"], event_payload)
        if process.returncode != 0 or result is None:
            stderr = process.stderr.read()[-2000:] if process.stderr else ""
            error = runner_error or {
                "code": "STRATEGY_EXECUTION_FAILED",
                "summary": stderr or "Backtest runner failed.",
                "retryable": False,
                "details": {},
            }
            if error.get("retryable") and task["attempts"] < self.settings.worker_max_attempts:
                self.repository.requeue_task(task_id, error)
            else:
                self._fail(task_id, str(error["code"]), str(error["summary"]))
            return None
        if job is not None:
            job.close()
        return result

    def _fail(self, task_id: str, code: str, summary: str) -> None:
        error = {"code": code, "summary": summary, "retryable": False, "details": {}}
        self.repository.update_task(task_id, status="failed", phase="failed", error=error)
        self.repository.add_event(task_id, "task.failed", {"phase": "failed", "error": error})

    @staticmethod
    def _terminate(process: subprocess.Popen[str]) -> None:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"], check=False, capture_output=True
            )
        else:
            process.kill()

    def run_forever(self) -> None:
        while True:
            if not self.run_once():
                time.sleep(self.settings.worker_poll_seconds)
