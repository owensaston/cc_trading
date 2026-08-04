import asyncio
import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from httpx import ASGITransport, AsyncClient

from quant.api.main import create_app
from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.control.security import issue_session_secrets
from quant.worker.service import WorkerService

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = REPO_ROOT / ".tools" / "fixtures" / "m3" / "generated"
NATIVE_AVAILABLE = importlib.util.find_spec("quant._quant_core") is not None
pytestmark = pytest.mark.skipif(
    not NATIVE_AVAILABLE or not (DATA_ROOT / "backtest-request.json").is_file(),
    reason="Native extension and generated M3 fixture are required.",
)

SOURCE = """\
def on_after_close(context, parameters):
    values = [Decimal(value) for value in context.history(parameters["instrument_id"])]
    if len(values) < 60:
        return TargetPortfolio()
    short = sum(values[-20:], Decimal("0")) / 20
    long = sum(values[-60:], Decimal("0")) / 60
    if short > long:
        return TargetPortfolio(positions=(TargetPosition(
            instrument_id=parameters["instrument_id"], weight=Decimal("1")
        ),))
    return TargetPortfolio()
"""


def test_real_worker_runs_controlled_strategy_and_builds_proxy_curve(tmp_path: Path) -> None:
    request = json.loads((DATA_ROOT / "backtest-request.json").read_text(encoding="utf-8"))
    instrument = request["universe"][0]
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", "hash")
    strategy = repository.create_strategy(owner, "SMA", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], SOURCE, "a" * 64,
        {"type": "object"}, {"instrument_id": instrument},
    )
    payload = {
        "strategy_version_id": version["strategy_version_id"],
        "data_snapshot_id": request["data_snapshot_id"], "universe": [instrument],
        "benchmark_instrument_id": instrument, "start_date": request["start_date"],
        "end_date": request["end_date"], "parameters": {"instrument_id": instrument},
        "initial_cash": request["initial_cash"],
        "execution_rule_version": request["execution_rule_version"],
        "fee_version": request["fee_version"], "slippage": request["slippage"],
        "max_participation_rate": request["max_participation_rate"],
        "risk_config": {}, "random_seed": 42,
    }
    task, _ = repository.submit_task(owner, "backtest", "native-worker-request", payload)
    settings = Settings(environment="test", local_data_root=DATA_ROOT,
                        artifact_root=tmp_path / "artifacts")

    assert WorkerService(settings, repository).run_once() is True
    completed = repository.get_task(owner, task["task_id"])
    assert completed is not None and completed["status"] == "completed", (
        completed["error"] if completed else None
    )
    experiment = repository.get_experiment(owner, completed["experiment_id"])
    assert experiment is not None
    assert experiment["presentation_manifest"]["benchmark_label"] == "沪深300 ETF代理"
    curve = pq.read_table(
        settings.artifact_root / experiment["artifact_relative_path"]
        / "presentation" / "equity_curve.parquet"
    )
    assert curve.num_rows == 85

    async def verify_api() -> None:
        secrets = issue_session_secrets()
        repository.create_session(
            owner, secrets.token_hash, secrets.csrf_token,
            datetime.now(UTC) + timedelta(hours=1),
        )
        app = create_app(settings, repository)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
            cookies={"quant_session": secrets.token},
        ) as client:
            curve_response = await client.get(
                f"/api/v1/experiments/{experiment['experiment_id']}/curve"
            )
            assert curve_response.status_code == 200
            assert curve_response.json()["benchmark_label"] == "沪深300 ETF代理"
            orders = await client.get(
                f"/api/v1/experiments/{experiment['experiment_id']}/artifacts/orders"
            )
            assert orders.status_code == 200
            assert (await client.get(
                f"/api/v1/experiments/{experiment['experiment_id']}/logs"
            )).status_code == 200

    asyncio.run(verify_api())
