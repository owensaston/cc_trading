"""M5 experiment comparison API tests with verified presentation curves."""

import asyncio
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch

from quant.api.main import create_app
from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.data.storage import sha256_file


def _presentation_curve(artifact_root: Path, experiment_id: str, values: list[str]) -> None:
    directory = artifact_root / "experiments" / experiment_id / "presentation"
    directory.mkdir(parents=True)
    schema = pa.schema([
        pa.field("trade_date", pa.date32(), nullable=False),
        pa.field("strategy_equity", pa.decimal128(20, 10), nullable=False),
    ])
    rows = [
        {"trade_date": date(2024, 1, 2 + index), "strategy_equity": Decimal(value)}
        for index, value in enumerate(values)
    ]
    path = directory / "equity_curve.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path, compression="zstd")
    (artifact_root / "experiments" / experiment_id / "manifest.json").write_text(
        json.dumps({"experiment_manifest_version": "1.1"}), encoding="utf-8"
    )


def _experiment(
    repository: InMemoryControlRepository, owner: str, artifact_root: Path,
    experiment_id: str, values: list[str], hash_value: str,
) -> None:
    strategy = repository.create_strategy(owner, f"strategy-{experiment_id}", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "b" * 64, {"type": "object"}, {}
    )
    backtest, _ = repository.submit_task(owner, "backtest", f"request-{experiment_id}", {
        "strategy_version_id": version["strategy_version_id"], "parameters": {},
    })
    _presentation_curve(artifact_root, experiment_id, values)
    curve_path = (
        artifact_root / "experiments" / experiment_id / "presentation" / "equity_curve.parquet"
    )
    manifest = {
        "files": [{
            "relative_path": "presentation/equity_curve.parquet",
            "sha256": sha256_file(curve_path),
            "row_count": len(values),
        }]
    }
    repository.save_experiment(
        backtest["task_id"], version["strategy_version_id"], "snapshot-1", "510300.SSE",
        {"experiment_id": experiment_id, "deterministic_result_hash": hash_value,
         "metrics": {"total_return": "0.010000"}},
        f"experiments/{experiment_id}", manifest, [],
    )


class FakeNative:
    def verify_experiment_json(self, artifact_root: str, experiment_id: str) -> str:
        return json.dumps({"experiment_id": experiment_id, "valid": True, "errors": []})


def _compare_scenario() -> None:
    async def scenario() -> None:
        from quant.control.security import hash_password, issue_session_secrets

        repository = InMemoryControlRepository()
        owner = repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        settings = Settings(environment="test", artifact_root=Path("C:/tmp/compare-artifacts"))
        app = create_app(settings, repository)
        secrets = issue_session_secrets()
        repository.create_session(owner, secrets.token_hash, secrets.csrf_token,
                                  __import__("datetime").datetime.now(
                                      __import__("datetime").UTC
                                  ) + __import__("datetime").timedelta(hours=1))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                               cookies={"quant_session": secrets.token}) as client:
            first = await client.get("/api/v1/experiments/compare", params={"ids": "exp-1"})
            assert first.status_code == 422
            missing = await client.get("/api/v1/experiments/compare",
                                       params={"ids": "exp-1,exp-missing"})
            assert missing.status_code == 404

    asyncio.run(scenario())


def test_compare_validates_counts_and_existence(tmp_path: Path) -> None:
    _compare_scenario()


def test_compare_aligns_curves_on_common_dates(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        "quant.api.main.importlib",
        __import__("types").SimpleNamespace(import_module=lambda name: FakeNative()),
    )

    async def scenario() -> None:
        from quant.control.security import hash_password, issue_session_secrets

        repository = InMemoryControlRepository()
        owner = repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        settings = Settings(environment="test", artifact_root=tmp_path / "artifacts")
        _experiment(repository, owner, settings.artifact_root, "exp-" + "a" * 24,
                    ["1.0000000000", "1.0100000000", "1.0200000000"], "a" * 64)
        _experiment(repository, owner, settings.artifact_root, "exp-" + "b" * 24,
                    ["0.9900000000", "1.0000000000"], "b" * 64)
        app = create_app(settings, repository)
        secrets = issue_session_secrets()
        repository.create_session(owner, secrets.token_hash, secrets.csrf_token,
                                  __import__("datetime").datetime.now(
                                      __import__("datetime").UTC
                                  ) + __import__("datetime").timedelta(hours=1))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                               cookies={"quant_session": secrets.token}) as client:
            response = await client.get("/api/v1/experiments/compare",
                                        params={"ids": "exp-" + "a" * 24 + ",exp-" + "b" * 24})
            assert response.status_code == 200
            body = response.json()
            assert len(body["experiments"]) == 2
            assert body["dates"] == ["2024-01-02", "2024-01-03"]
            assert body["series"][f"exp-{'a' * 24}"] == [
                "1.0000000000", "1.0100000000",
            ]
            assert body["series"][f"exp-{'b' * 24}"] == ["0.9900000000", "1.0000000000"]
            assert body["experiments"][0]["metrics"]["total_return"] == "0.010000"

    asyncio.run(scenario())
