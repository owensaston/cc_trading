from __future__ import annotations

import importlib.util
import json
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from quant.backtest import BacktestRequest, SmaTrendStrategy, run

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = REPO_ROOT / ".tools" / "fixtures" / "m3" / "generated"
GOLDEN = json.loads(
    (REPO_ROOT / "tools" / "fixtures" / "m3" / "golden-invariants.json").read_text(
        encoding="utf-8"
    )
)["sma_20_60_benchmark"]
NATIVE_AVAILABLE = importlib.util.find_spec("quant._quant_core") is not None

pytestmark = pytest.mark.skipif(
    not NATIVE_AVAILABLE or not (DATA_ROOT / "backtest-request.json").is_file(),
    reason="Native extension and generated M3 fixture are required.",
)


def _request() -> BacktestRequest:
    payload = json.loads((DATA_ROOT / "backtest-request.json").read_text(encoding="utf-8"))
    return BacktestRequest(
        data_snapshot_id=payload["data_snapshot_id"],
        strategy_snapshot=payload["strategy_snapshot"],
        universe=tuple(payload["universe"]),
        start_date=date.fromisoformat(payload["start_date"]),
        end_date=date.fromisoformat(payload["end_date"]),
        execution_rule_version=payload["execution_rule_version"],
        fee_version=payload["fee_version"],
        slippage=payload["slippage"],
        max_participation_rate=Decimal(payload["max_participation_rate"]),
        risk_config=payload["risk_config"],
        initial_cash=Decimal(payload["initial_cash"]),
        random_seed=payload["random_seed"],
    )


def test_cli_equivalent_and_python_strategy_have_identical_domain_hash(tmp_path: Path) -> None:
    request = _request()
    progress: list[dict[str, object]] = []
    built_in = run(
        request,
        data_root=DATA_ROOT,
        artifact_root=tmp_path / "built-in",
        progress=progress.append,
    )
    python_strategy = run(
        request,
        SmaTrendStrategy(request.universe[0]),
        data_root=DATA_ROOT,
        artifact_root=tmp_path / "python",
    )

    assert built_in.deterministic_result_hash == python_strategy.deterministic_result_hash
    assert built_in.metrics == python_strategy.metrics
    assert built_in.deterministic_result_hash == GOLDEN["deterministic_result_hash"]
    assert built_in.metrics == GOLDEN["metrics"]
    assert len(progress) == GOLDEN["artifact_rows"]["daily_assets.parquet"]
    assert progress[-1]["completed_days"] == progress[-1]["total_days"]
    artifact_directory = Path(built_in.artifact_directory)
    assert {
        name: pq.ParquetFile(artifact_directory / name).metadata.num_rows
        for name in GOLDEN["artifact_rows"]
    } == GOLDEN["artifact_rows"]


def test_experiment_manifest_records_engine_version_without_changing_hash(tmp_path: Path) -> None:
    result = run(
        _request(),
        data_root=DATA_ROOT,
        artifact_root=tmp_path / "manifest",
    )
    manifest = json.loads(
        (tmp_path / "manifest" / "experiments" / result.experiment_id / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["experiment_manifest_version"] == "1.1"
    assert manifest["engine_version"] == "0.1.0"
    assert result.deterministic_result_hash == GOLDEN["deterministic_result_hash"]


def test_native_experiment_verifier_detects_tampering(tmp_path: Path) -> None:
    from quant import _quant_core

    result = run(
        _request(),
        data_root=DATA_ROOT,
        artifact_root=tmp_path / "verify",
    )
    verification = json.loads(
        _quant_core.verify_experiment_json(
            str(tmp_path / "verify"),
            result.experiment_id,
        )
    )
    assert verification == {
        "errors": [],
        "experiment_id": result.experiment_id,
        "valid": True,
    }

    tampered_root = tmp_path / "tampered"
    shutil.copytree(tmp_path / "verify", tampered_root)
    results_path = tampered_root / "experiments" / result.experiment_id / "results.json"
    results_path.write_text("{}", encoding="utf-8")
    tampered = json.loads(
        _quant_core.verify_experiment_json(str(tampered_root), result.experiment_id)
    )
    assert tampered["valid"] is False
    assert "hash:results.json" in tampered["errors"]
