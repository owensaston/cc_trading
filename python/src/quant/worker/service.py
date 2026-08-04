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
from ctypes import wintypes
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from uuid6 import uuid7

from quant.config import Settings
from quant.control.repository import InMemoryControlRepository, SqlControlRepository, utcnow
from quant.data.storage import sha256_file
from quant.provenance import capture
from quant.version import __version__


class _WindowsJob:  # pragma: no cover - exercised by the Windows integration gate
    def __init__(self, process_id: int, memory_limit_mb: int) -> None:
        self.handle: int | None = None
        if os.name != "nt":
            return

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )]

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
                ("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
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
    if not task_id or any(character not in "0123456789abcdefghijklmnopqrstuvwxyz-" for character in task_id):
        raise ValueError("Invalid task id.")
    path = (root / "staging" / "tasks" / task_id).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Unsafe task path.")
    return path


def _backtest_request(payload: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
    return {
        "request_schema_version": "1.1", "data_snapshot_id": payload["data_snapshot_id"],
        "strategy_snapshot": {"name": "controlled_python", "version": version["source_sha256"]},
        "universe": payload["universe"], "start_date": payload["start_date"],
        "end_date": payload["end_date"], "execution_rule_version": payload["execution_rule_version"],
        "fee_version": payload["fee_version"], "slippage": payload["slippage"],
        "max_participation_rate": payload["max_participation_rate"],
        "risk_config": payload["risk_config"], "initial_cash": payload["initial_cash"],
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
    manifest = json.loads((data_root / member["manifest_relative_path"]).read_text(encoding="utf-8"))
    tables = [pq.ParquetFile(data_root / item["relative_path"]).read() for item in manifest["files"]]
    table = pa.concat_tables(tables) if len(tables) > 1 else tables[0]
    return table.filter(pc.equal(table["instrument_id"], instrument_id)).select(["trade_date", "close"])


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
        rows.append({"trade_date": item["trade_date"], "strategy_equity": strategy_value,
                     "strategy_drawdown": (strategy_value / strategy_peak - 1).quantize(
                         quantum, rounding=ROUND_HALF_UP
                     ),
                     "benchmark_equity": benchmark_value,
                     "benchmark_drawdown": (benchmark_value / benchmark_peak - 1).quantize(
                         quantum, rounding=ROUND_HALF_UP
                     )})
    schema = pa.schema([
        pa.field("trade_date", pa.date32(), nullable=False),
        pa.field("strategy_equity", pa.decimal128(20, 10), nullable=False),
        pa.field("strategy_drawdown", pa.decimal128(20, 10), nullable=False),
        pa.field("benchmark_equity", pa.decimal128(20, 10), nullable=False),
        pa.field("benchmark_drawdown", pa.decimal128(20, 10), nullable=False),
    ])
    presentation = directory / "presentation"
    presentation.mkdir(exist_ok=True)
    curve_path = presentation / "equity_curve.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), curve_path, compression="zstd")
    snapshot_manifest_path = (
        settings.local_data_root / "snapshots" / f"snapshot={payload['data_snapshot_id']}" / "manifest.json"
    )
    manifest = {
        "presentation_manifest_version": "1.0", "experiment_id": experiment_id,
        "benchmark_instrument_id": payload["benchmark_instrument_id"],
        "benchmark_label": "沪深300 ETF代理", "source_experiment_manifest_sha256": native_manifest_hash,
        "source_snapshot_manifest_sha256": sha256_file(snapshot_manifest_path),
        "files": [{"relative_path": "presentation/equity_curve.parquet",
                   "sha256": sha256_file(curve_path), "row_count": len(rows)}],
    }
    manifest_path = presentation / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                        separators=(",", ":")), encoding="utf-8")
    artifacts = [{"kind": "equity_curve", "path": "presentation/equity_curve.parquet",
                  "hash": sha256_file(curve_path), "rows": len(rows), "schema_metadata": {}}]
    return manifest, artifacts


class WorkerService:
    def __init__(self, settings: Settings,
                 repository: InMemoryControlRepository | SqlControlRepository) -> None:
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
        self._fail(task["task_id"], "UNSUPPORTED_TASK_TYPE", f"Task type '{task_type}' is not supported.")
        return True

    def _run_backtest(self, task: dict[str, Any]) -> bool:
        task_id, payload = task["task_id"], task["request_payload"]
        version = self.repository.get_strategy_version(task["owner_id"], payload["strategy_version_id"])
        if version is None:
            self._fail(task_id, "STRATEGY_VERSION_NOT_FOUND", "Strategy version is unavailable.")
            return True
        provenance = capture()
        result = self._execute_runner(task, {
            "source": version["source"], "parameters": payload["parameters"],
            "request": _backtest_request(payload, version),
            "data_root": str(self.settings.local_data_root),
            "artifact_root": str(self.settings.artifact_root),
        })
        if result is None:
            return True
        try:
            self.repository.update_task(task_id, status="finalizing", phase="finalizing", progress=90)
            manifest, artifacts = build_presentation(self.settings, result, payload)
            self.repository.save_experiment(
                task_id, payload["strategy_version_id"], payload["data_snapshot_id"],
                payload["benchmark_instrument_id"], result,
                f"experiments/{result['experiment_id']}", manifest, artifacts,
                provenance=provenance,
            )
        except Exception as error:
            self._fail(task_id, str(error) if str(error).isupper() else "EXPERIMENT_FINALIZATION_FAILED", str(error))
        return True

    def _run_replay(self, task: dict[str, Any]) -> bool:
        task_id, payload = task["task_id"], task["request_payload"]
        experiment_id = payload["experiment_id"]
        experiment = self.repository.get_experiment(task["owner_id"], experiment_id)
        if experiment is None:
            self._fail(task_id, "EXPERIMENT_NOT_FOUND", "Experiment is unavailable.")
            return True
        if experiment["status"] != "completed":
            self._fail(task_id, "EXPERIMENT_NOT_COMPLETED", "Only completed experiments can be replayed.")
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
            self._fail(task_id, "REPLAY_ARTIFACT_INTEGRITY_FAILED",
                       "Experiment artifacts failed integrity verification.")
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
                self._fail(task_id, "STRATEGY_VERSION_NOT_FOUND", "Strategy version is unavailable.")
                return True
            source = version["source"]
            original = self.repository.get_task(task["owner_id"], experiment["task_id"])
            if original is not None:
                parameters = original["request_payload"].get("parameters", {})
        replay_root = self.settings.artifact_root / "replays" / task_id
        replay_root.mkdir(parents=True, exist_ok=True)
        provenance = capture()
        result = self._execute_runner(task, {
            "source": source, "parameters": parameters, "request": request,
            "data_root": str(self.settings.local_data_root),
            "artifact_root": str(replay_root),
        })
        if result is None:
            return True
        matched = result["deterministic_result_hash"] == experiment["deterministic_result_hash"]
        self.repository.record_experiment_replay({
            "replay_id": str(uuid7()), "experiment_id": experiment_id, "task_id": task_id,
            "engine_version": provenance["engine_version"],
            "producer_git_sha": provenance["producer_git_sha"],
            "producer_code_hash": provenance["producer_code_hash"],
            "expected_hash": experiment["deterministic_result_hash"],
            "replay_hash": result["deterministic_result_hash"],
            "hash_matched": matched, "ran_at_utc": utcnow(),
            "details": {"replay_artifact_root": f"replays/{task_id}"},
        })
        self.repository.update_task(task_id, status="completed", phase="completed", progress=100)
        self.repository.add_event(task_id, "task.completed", {
            "phase": "completed", "progress": 100, "experiment_id": experiment_id,
            "hash_matched": matched,
        })
        return True

    def _run_archive(self, task: dict[str, Any]) -> bool:
        task_id, payload = task["task_id"], task["request_payload"]
        experiment_id = payload["experiment_id"]
        experiment = self.repository.get_experiment(task["owner_id"], experiment_id)
        if experiment is None:
            self._fail(task_id, "EXPERIMENT_NOT_FOUND", "Experiment is unavailable.")
            return True
        if experiment["status"] != "completed":
            self._fail(task_id, "EXPERIMENT_NOT_COMPLETED", "Only completed experiments can be archived.")
            return True
        nas_root = self.settings.nas_archive_root
        if nas_root is None:
            self._fail(task_id, "ARCHIVE_ROOT_UNAVAILABLE", "The archive root is not configured.")
            return True
        source = self.settings.artifact_root / experiment["artifact_relative_path"]
        if not source.is_dir():
            self._fail(task_id, "EXPERIMENT_ARTIFACTS_MISSING", "Experiment artifacts are unavailable.")
            return True
        current = self.repository.get_task(task["owner_id"], task_id)
        if current and current["cancel_requested"]:
            self.repository.update_task(task_id, status="cancelled", phase="cancelled")
            self.repository.add_event(task_id, "task.cancelled", {"phase": "cancelled",
                                                                   "progress": current["progress"]})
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
            self.repository.record_archive_attempt(
                experiment_id, str(target), "archived", details
            )
            self.repository.update_task(task_id, status="completed", phase="completed", progress=100)
            self.repository.add_event(task_id, "task.completed", {
                "phase": "completed", "progress": 100, "experiment_id": experiment_id,
            })
        except Exception as error:
            code = str(error) if str(error).isupper() else "ARCHIVE_FAILED"
            details["error"] = str(error)
            self.repository.record_archive_attempt(experiment_id, str(target), "failed", details)
            self._fail(task_id, code, str(error))
        return True

    def _execute_runner(self, task: dict[str, Any], runner_input: dict[str, Any]) -> dict[str, Any] | None:
        task_id = task["task_id"]
        staging = _safe_task_path(self.settings.artifact_root, task_id)
        staging.mkdir(parents=True, exist_ok=True)
        runner_input_path = staging / "runner-input.json"
        runner_input_path.write_text(json.dumps(runner_input, default=str), encoding="utf-8")
        self.repository.update_task(task_id, status="running", phase="running", progress=5)
        self.repository.add_event(task_id, "task.running", {"phase": "running", "progress": 5})
        process = subprocess.Popen(
            [sys.executable, "-m", "quant.worker.runner", str(runner_input_path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
        job: Any = None
        try:
            job = (
                _WindowsJob(process.pid, self.settings.task_memory_limit_mb)
                if self.settings.environment != "test" else None
            )
        except Exception:
            self._terminate(process)
            self._fail(task_id, "PROCESS_LIMIT_SETUP_FAILED", "Worker could not constrain the strategy process.")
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
                self.repository.add_event(task_id, "task.cancelled", {"phase": "cancelled",
                                                                       "progress": current["progress"]})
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
            self.repository.update_task(task_id, phase=event_payload.get("phase", "running"),
                                        progress=progress)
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
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           check=False, capture_output=True)
        else:
            process.kill()

    def run_forever(self) -> None:
        while True:
            if not self.run_once():
                time.sleep(self.settings.worker_poll_seconds)
