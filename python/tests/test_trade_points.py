"""Trade-point aggregation and experiment API coverage."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
from httpx import ASGITransport, AsyncClient

from quant.api.main import create_app
from quant.backtest.trade_points import build_trade_points
from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.control.security import hash_password


def test_build_trade_points_classifies_position_changes() -> None:
    result = build_trade_points(
        experiment_id="exp-1",
        data_snapshot_id="snapshot-1",
        request={"initial_positions": {"AAA.SSE": {"total": 100, "sellable": 100}}},
        orders=[
            {"order_id": "buy-1", "instrument_id": "AAA.SSE", "side": "buy", "quantity": 100,
             "created_date": date(2024, 1, 2), "status": "filled"},
            {"order_id": "sell-1", "instrument_id": "AAA.SSE", "side": "sell", "quantity": 50,
             "created_date": date(2024, 1, 3), "status": "filled"},
            {
                "order_id": "sell-2", "instrument_id": "AAA.SSE", "side": "sell", "quantity": 150,
                "created_date": date(2024, 1, 4), "status": "rejected",
                "terminal_code": "INSUFFICIENT_SELLABLE",
            },
        ],
        fills=[
            {"order_id": "sell-1", "instrument_id": "AAA.SSE", "side": "sell", "quantity": 50,
             "price": Decimal("4.1234"), "trade_date": date(2024, 1, 4)},
            {"order_id": "buy-1", "instrument_id": "AAA.SSE", "side": "buy", "quantity": 100,
             "price": Decimal("4.0000"), "trade_date": date(2024, 1, 3)},
        ],
        rejections=[
            {"order_id": "sell-2", "code": "INSUFFICIENT_SELLABLE", "trade_date": date(2024, 1, 4)},
        ],
    )

    executions = [item for item in result["items"] if item["event_type"] == "execution"]
    assert [(item["event_date"], item["action"]) for item in executions] == [
        ("2024-01-03", "add"),
        ("2024-01-04", "reduce"),
    ]
    assert executions[0]["signal_date"] == "2024-01-02"
    assert executions[0]["price"] == "4.0000"
    assert executions[1]["position_before"] == "200"
    assert executions[1]["position_after"] == "150"
    assert result["instruments"] == [{
        "instrument_id": "AAA.SSE", "point_count": 6,
        "first_date": "2024-01-02", "last_date": "2024-01-04",
    }]


def test_build_trade_points_classifies_open_and_close() -> None:
    result = build_trade_points(
        experiment_id="exp-2", data_snapshot_id="snapshot-1", request={},
        orders=[
            {"order_id": "buy-1", "instrument_id": "AAA.SSE", "side": "buy", "quantity": 100,
             "created_date": "2024-01-02", "status": "filled"},
            {"order_id": "sell-1", "instrument_id": "AAA.SSE", "side": "sell", "quantity": 100,
             "created_date": "2024-01-03", "status": "filled"},
        ],
        fills=[
            {"order_id": "buy-1", "instrument_id": "AAA.SSE", "side": "buy", "quantity": 100,
             "price": "4.0000", "trade_date": "2024-01-03"},
            {"order_id": "sell-1", "instrument_id": "AAA.SSE", "side": "sell", "quantity": 100,
             "price": "4.1000", "trade_date": "2024-01-04"},
        ],
        rejections=[],
    )
    assert [item["action"] for item in result["items"] if item["event_type"] == "execution"] == [
        "open", "close"
    ]


def test_build_trade_points_downgrades_invalid_sell_and_handles_empty_artifacts() -> None:
    result = build_trade_points(
        experiment_id="exp-3", data_snapshot_id="snapshot-1", request={},
        orders=[{
            "order_id": "sell-1", "instrument_id": "AAA.SSE", "side": "sell", "quantity": 100,
            "created_date": "2024-01-02", "status": "rejected",
        }],
        fills=[{
            "order_id": "sell-1", "instrument_id": "AAA.SSE", "side": "sell", "quantity": 100,
            "price": "4.0000", "trade_date": "2024-01-03",
        }],
        rejections=[],
    )
    execution = next(item for item in result["items"] if item["event_type"] == "execution")
    assert execution["action"] == "sell"
    assert execution["position_before"] == "0"
    assert execution["position_after"] is None

    empty = build_trade_points(
        experiment_id="exp-empty", data_snapshot_id="snapshot-1", request={},
        orders=[], fills=[], rejections=[],
    )
    assert empty["total"] == 0
    assert empty["instruments"] == []


def _write_artifacts(root: Path, experiment_id: str) -> None:
    directory = root / "experiments" / experiment_id
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{}", encoding="utf-8")
    (directory / "request.json").write_text(json.dumps({"initial_positions": {}}), encoding="utf-8")
    pq.write_table(
        pa.Table.from_pylist([
            {"order_id": "order-1", "instrument_id": "AAA.SSE", "side": "buy", "quantity": 100,
             "filled_quantity": 100, "created_date": date(2024, 1, 2), "status": "filled",
             "terminal_code": None},
        ], schema=pa.schema([
            pa.field("order_id", pa.string()), pa.field("instrument_id", pa.string()),
            pa.field("side", pa.string()), pa.field("quantity", pa.int64()),
            pa.field("filled_quantity", pa.int64()), pa.field("created_date", pa.date32()),
            pa.field("status", pa.string()), pa.field("terminal_code", pa.string()),
        ])), directory / "orders.parquet"
    )
    pq.write_table(
        pa.Table.from_pylist([
            {"order_id": "order-1", "instrument_id": "AAA.SSE", "side": "buy", "quantity": 100,
             "price": Decimal("4.0000"), "notional": Decimal("400.0000"),
             "commission": Decimal("5.0000"), "stamp_tax": Decimal("0.0000"),
             "transfer_fee": Decimal("0.0040"), "trade_date": date(2024, 1, 3)},
        ], schema=pa.schema([
            pa.field("order_id", pa.string()), pa.field("instrument_id", pa.string()),
            pa.field("side", pa.string()), pa.field("quantity", pa.int64()),
            pa.field("price", pa.decimal128(20, 4)), pa.field("notional", pa.decimal128(20, 4)),
            pa.field("commission", pa.decimal128(20, 4)),
            pa.field("stamp_tax", pa.decimal128(20, 4)),
            pa.field("transfer_fee", pa.decimal128(20, 4)), pa.field("trade_date", pa.date32()),
        ])), directory / "fills.parquet"
    )
    pq.write_table(
        pa.Table.from_pylist([], schema=pa.schema([
            pa.field("order_id", pa.string()), pa.field("code", pa.string()),
            pa.field("trade_date", pa.date32()),
        ])), directory / "rejections.parquet"
    )


def test_trade_points_api_reads_verified_experiment_artifacts(
    tmp_path: Path, monkeypatch: object
) -> None:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
    strategy = repository.create_strategy(owner, "Trade points", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "a" * 64, {"type": "object"}, {}
    )
    task, _ = repository.submit_task(owner, "backtest", "trade-points-request", {
        "strategy_version_id": version["strategy_version_id"], "parameters": {},
    })
    experiment_id = "exp-" + "a" * 24
    _write_artifacts(tmp_path / "artifacts", experiment_id)
    repository.save_experiment(
        task["task_id"], version["strategy_version_id"], "snapshot-1", "AAA.SSE",
        {"experiment_id": experiment_id, "deterministic_result_hash": "b" * 64, "metrics": {}},
        f"experiments/{experiment_id}", {}, [],
    )
    monkeypatch.setattr(
        "quant.api.main.importlib",
        SimpleNamespace(import_module=lambda name: SimpleNamespace(
            verify_experiment_json=lambda artifact_root, experiment: json.dumps({"valid": True})
        )),
    )

    async def scenario() -> None:
        app = create_app(
            Settings(environment="test", artifact_root=tmp_path / "artifacts"), repository
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            assert login.status_code == 200
            response = await client.get(f"/api/v1/experiments/{experiment_id}/trade-points")
            assert response.status_code == 200
            body = response.json()
            assert body["data_snapshot_id"] == "snapshot-1"
            assert body["items"][1]["event_type"] == "execution"
            assert body["items"][1]["price"] == "4.0000"

    asyncio.run(scenario())
