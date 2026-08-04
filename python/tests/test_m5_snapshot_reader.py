"""M5 snapshot-scoped market data reader tests on a synthetic immutable snapshot."""

import asyncio
import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from httpx import ASGITransport, AsyncClient
from uuid6 import uuid7

from quant.api.main import create_app
from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.control.security import hash_password
from quant.data.models import (
    DatasetManifest,
    DatasetName,
    DataSnapshotManifest,
    PublishedFile,
    QualityReport,
    SnapshotMember,
)
from quant.data.snapshot_reader import SnapshotMarketReader, SnapshotReadError, _partition_overlaps
from quant.data.storage import sha256_file

INSTRUMENT_1 = "600000.SSE"
INSTRUMENT_2 = "510300.SSE"
DATES = [date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5),
         date(2024, 1, 8)]
SNAPSHOT_ID = "019fbc98-1111-2222-3333-444444444444"


def _table(rows: list[dict[str, object]], schema: pa.Schema) -> pa.Table:
    return pa.Table.from_pylist(rows, schema=schema)


def _price(value: float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def _write_manifest(
    root: Path, dataset: DatasetName, version_id: str, files: list[dict[str, object]],
    *, row_count: int, min_date: date | None, max_date: date | None,
) -> str:
    manifest = DatasetManifest(
        dataset=dataset, data_version=version_id, status="published", source=("synthetic",),
        source_query_window={}, canonical_schema_version=f"{dataset.value.replace('_', '-')}/1.0",
        created_at_utc=datetime.now(UTC), published_at_utc=datetime.now(UTC),
        producer_git_sha="test", producer_code_hash="test", row_count=row_count,
        instrument_count=2, min_trade_date=min_date, max_trade_date=max_date,
        files=tuple(PublishedFile.model_validate(item) for item in files),
        quality_report=QualityReport(
            result="passed", findings=(), row_count=row_count, content_fingerprint="test"
        ),
        archive_status="not_configured",
    )
    directory = root / "manifests" / f"dataset={dataset.value}" / f"version={version_id}"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "manifest.json"
    payload = manifest.model_dump_json(indent=2).encode("utf-8")
    path.write_bytes(payload)
    (directory / "manifest.sha256").write_text(
        hashlib.sha256(payload).hexdigest() + "  manifest.json\n", encoding="ascii"
    )
    return path.relative_to(root).as_posix()


def _bars_rows(instrument_id: str) -> list[dict[str, object]]:
    base = 4.0 if instrument_id == INSTRUMENT_1 else 3.8
    rows: list[dict[str, object]] = []
    previous = _price(base)
    for index, day in enumerate(DATES):
        close = _price(base + index * 0.05)
        open_value = close
        if instrument_id == INSTRUMENT_1 and day == DATES[2]:
            open_value = _price(previous * Decimal("1.1"))
        if instrument_id == INSTRUMENT_1 and day == DATES[3]:
            open_value = _price(previous * Decimal("0.9"))
        rows.append({
            "instrument_id": instrument_id, "exchange": "SSE", "asset_type": "equity",
            "trade_date": day, "open": open_value, "high": max(open_value, close),
            "low": min(open_value, close), "close": close, "prev_close": previous,
            "volume": 1200, "turnover": _price(1200 * float(close)),
            "source": "synthetic", "ingested_at_utc": datetime.now(UTC),
        })
        previous = close
    return rows


def build_snapshot(root: Path) -> DataSnapshotManifest:
    daily_version = str(uuid7())
    daily_files: list[dict[str, object]] = []
    daily_rows: list[dict[str, object]] = []
    for part_index, instrument in enumerate((INSTRUMENT_1, INSTRUMENT_2)):
        rows = _bars_rows(instrument)
        daily_rows.extend(rows)
        directory = (
            root / "silver" / "dataset=daily_bars" / f"version={daily_version}"
            / "year=2024" / "month=01"
        )
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"part-{part_index:05d}.parquet"
        pq.write_table(_table(rows, _daily_schema()), path, compression="zstd")
        daily_files.append({"relative_path": path.relative_to(root).as_posix(),
                            "sha256": sha256_file(path), "row_count": len(rows),
                            "size_bytes": path.stat().st_size})
    daily_manifest = _write_manifest(
        root, DatasetName.DAILY_BARS, daily_version, daily_files,
        row_count=len(daily_rows), min_date=DATES[0], max_date=DATES[-1],
    )

    adjusted_version = str(uuid7())
    adjusted_directory = (
        root / "gold" / "dataset=adjusted_daily_bars" / f"version={adjusted_version}"
    )
    adjusted_directory.mkdir(parents=True)
    adjusted_rows: list[dict[str, object]] = []
    for instrument in (INSTRUMENT_1, INSTRUMENT_2):
        for index, day in enumerate(DATES):
            adjusted_rows.append({
                "instrument_id": instrument, "exchange": "SSE", "asset_type": "equity",
                "trade_date": day, "open": _price(4.0 + index * 0.05),
                "high": _price(4.0 + index * 0.06), "low": _price(3.9 + index * 0.05),
                "close": _price(4.0 + index * 0.05), "adjustment_factor": Decimal("1.0000000000"),
                "adjustment_policy": "qfq", "source_data_version": daily_version,
                "factor_data_version": "none",
            })
    adjusted_path = adjusted_directory / "part-00000.parquet"
    pq.write_table(_table(adjusted_rows, _adjusted_schema()), adjusted_path, compression="zstd")
    adjusted_manifest = _write_manifest(
        root, DatasetName.ADJUSTED_DAILY_BARS, adjusted_version,
        [{"relative_path": adjusted_path.relative_to(root).as_posix(),
          "sha256": sha256_file(adjusted_path), "row_count": len(adjusted_rows),
          "size_bytes": adjusted_path.stat().st_size}],
        row_count=len(adjusted_rows), min_date=DATES[0], max_date=DATES[-1],
    )

    status_version = str(uuid7())
    status_directory = root / "silver" / "dataset=trading_status" / f"version={status_version}"
    status_directory.mkdir(parents=True)
    status_rows = [
        {"instrument_id": instrument, "exchange": "SSE", "asset_type": "equity",
         "trade_date": day, "status": "suspended" if (
             instrument == INSTRUMENT_2 and day == DATES[2]
         ) else "trading", "source": "synthetic", "ingested_at_utc": datetime.now(UTC)}
        for instrument in (INSTRUMENT_1, INSTRUMENT_2) for day in DATES
    ]
    status_path = status_directory / "part-00000.parquet"
    pq.write_table(_table(status_rows, _status_schema()), status_path, compression="zstd")
    status_manifest = _write_manifest(
        root, DatasetName.TRADING_STATUS, status_version,
        [{"relative_path": status_path.relative_to(root).as_posix(),
          "sha256": sha256_file(status_path), "row_count": len(status_rows),
          "size_bytes": status_path.stat().st_size}],
        row_count=len(status_rows), min_date=DATES[0], max_date=DATES[-1],
    )

    limits_version = str(uuid7())
    limits_directory = root / "silver" / "dataset=price_limits" / f"version={limits_version}"
    limits_directory.mkdir(parents=True)
    limit_rows: list[dict[str, object]] = []
    for instrument in (INSTRUMENT_1, INSTRUMENT_2):
        for row in _bars_rows(instrument):
            previous = row["prev_close"]
            assert previous is not None
            limit_rows.append({
                "instrument_id": instrument, "exchange": "SSE", "asset_type": "equity",
                "trade_date": row["trade_date"],
                "upper_limit": _price(float(previous) * 1.1),
                "lower_limit": _price(float(previous) * 0.9), "rule_version": "cn-2024-v1",
                "source": "synthetic", "ingested_at_utc": datetime.now(UTC),
            })
    limits_path = limits_directory / "part-00000.parquet"
    pq.write_table(_table(limit_rows, _limits_schema()), limits_path, compression="zstd")
    limits_manifest = _write_manifest(
        root, DatasetName.PRICE_LIMITS, limits_version,
        [{"relative_path": limits_path.relative_to(root).as_posix(),
          "sha256": sha256_file(limits_path), "row_count": len(limit_rows),
          "size_bytes": limits_path.stat().st_size}],
        row_count=len(limit_rows), min_date=DATES[0], max_date=DATES[-1],
    )

    instruments_version = str(uuid7())
    instruments_directory = (
        root / "silver" / "dataset=instruments" / f"version={instruments_version}"
    )
    instruments_directory.mkdir(parents=True)
    instrument_rows = [
        {"instrument_id": INSTRUMENT_1, "exchange": "SSE", "local_code": "600000",
         "name": "test-equity", "asset_type": "equity", "listed_date": date(2000, 1, 1),
         "delisted_date": None, "is_st": False, "source": "synthetic",
         "ingested_at_utc": datetime.now(UTC)},
        {"instrument_id": INSTRUMENT_2, "exchange": "SSE", "local_code": "510300",
         "name": "test-etf", "asset_type": "etf", "listed_date": date(2000, 1, 1),
         "delisted_date": None, "is_st": True, "source": "synthetic",
         "ingested_at_utc": datetime.now(UTC)},
    ]
    instruments_path = instruments_directory / "part-00000.parquet"
    pq.write_table(_table(instrument_rows, _instruments_schema()), instruments_path,
                   compression="zstd")
    instruments_manifest = _write_manifest(
        root, DatasetName.INSTRUMENTS, instruments_version,
        [{"relative_path": instruments_path.relative_to(root).as_posix(),
          "sha256": sha256_file(instruments_path), "row_count": len(instrument_rows),
          "size_bytes": instruments_path.stat().st_size}],
        row_count=len(instrument_rows), min_date=None, max_date=None,
    )

    manifest = DataSnapshotManifest(
        data_snapshot_id=SNAPSHOT_ID, created_at_utc=datetime.now(UTC),
        start_date=DATES[0], end_date=DATES[-1],
        members=(
            SnapshotMember(dataset=DatasetName.INSTRUMENTS, data_version=instruments_version,
                           manifest_relative_path=instruments_manifest,
                           manifest_sha256=sha256_file(root / instruments_manifest)),
            SnapshotMember(dataset=DatasetName.DAILY_BARS, data_version=daily_version,
                           manifest_relative_path=daily_manifest,
                           manifest_sha256=sha256_file(root / daily_manifest),
                           min_trade_date=DATES[0], max_trade_date=DATES[-1]),
            SnapshotMember(dataset=DatasetName.ADJUSTED_DAILY_BARS, data_version=adjusted_version,
                           manifest_relative_path=adjusted_manifest,
                           manifest_sha256=sha256_file(root / adjusted_manifest),
                           min_trade_date=DATES[0], max_trade_date=DATES[-1]),
            SnapshotMember(dataset=DatasetName.TRADING_STATUS, data_version=status_version,
                           manifest_relative_path=status_manifest,
                           manifest_sha256=sha256_file(root / status_manifest),
                           min_trade_date=DATES[0], max_trade_date=DATES[-1]),
            SnapshotMember(dataset=DatasetName.PRICE_LIMITS, data_version=limits_version,
                           manifest_relative_path=limits_manifest,
                           manifest_sha256=sha256_file(root / limits_manifest),
                           min_trade_date=DATES[0], max_trade_date=DATES[-1]),
        ),
    )
    snapshot_directory = root / "snapshots" / f"snapshot={SNAPSHOT_ID}"
    snapshot_directory.mkdir(parents=True)
    payload = manifest.model_dump_json(indent=2).encode("utf-8")
    (snapshot_directory / "manifest.json").write_bytes(payload)
    (snapshot_directory / "manifest.sha256").write_text(
        hashlib.sha256(payload).hexdigest() + "  manifest.json\n", encoding="ascii"
    )
    return manifest


def _daily_schema() -> pa.Schema:
    from quant.data.schemas import PRICE, UTC_TIMESTAMP
    return pa.schema([
        ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
        ("asset_type", pa.string(), False), ("trade_date", pa.date32(), False),
        ("open", PRICE, False), ("high", PRICE, False), ("low", PRICE, False),
        ("close", PRICE, False), ("prev_close", PRICE, True), ("volume", pa.int64(), False),
        ("turnover", pa.decimal128(24, 4), False), ("source", pa.string(), False),
        ("ingested_at_utc", UTC_TIMESTAMP, False),
    ])


def _adjusted_schema() -> pa.Schema:
    return pa.schema([
        ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
        ("asset_type", pa.string(), False), ("trade_date", pa.date32(), False),
        ("open", pa.decimal128(24, 4), False), ("high", pa.decimal128(24, 4), False),
        ("low", pa.decimal128(24, 4), False), ("close", pa.decimal128(24, 4), False),
        ("adjustment_factor", pa.decimal128(24, 10), False),
        ("adjustment_policy", pa.string(), False),
        ("source_data_version", pa.string(), False), ("factor_data_version", pa.string(), False),
    ])


def _status_schema() -> pa.Schema:
    return pa.schema([
        ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
        ("asset_type", pa.string(), False), ("trade_date", pa.date32(), False),
        ("status", pa.string(), False), ("source", pa.string(), False),
        ("ingested_at_utc", pa.timestamp("us", tz="UTC"), False),
    ])


def _limits_schema() -> pa.Schema:
    from quant.data.schemas import PRICE, UTC_TIMESTAMP
    return pa.schema([
        ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
        ("asset_type", pa.string(), False), ("trade_date", pa.date32(), False),
        ("upper_limit", PRICE, False), ("lower_limit", PRICE, False),
        ("rule_version", pa.string(), False), ("source", pa.string(), False),
        ("ingested_at_utc", UTC_TIMESTAMP, False),
    ])


def _instruments_schema() -> pa.Schema:
    return pa.schema([
        ("instrument_id", pa.string(), False), ("exchange", pa.string(), False),
        ("local_code", pa.string(), False), ("name", pa.string(), False),
        ("asset_type", pa.string(), False), ("listed_date", pa.date32(), True),
        ("delisted_date", pa.date32(), True), ("is_st", pa.bool_(), False),
        ("source", pa.string(), False), ("ingested_at_utc", pa.timestamp("us", tz="UTC"), False),
    ])


def _reader(root: Path) -> SnapshotMarketReader:
    manifest = DataSnapshotManifest.model_validate_json(
        (root / "snapshots" / f"snapshot={SNAPSHOT_ID}" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    return SnapshotMarketReader(root, manifest)


def test_daily_bars_instruments_returns_covered_set(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)
    reader = _reader(root)

    assert reader.daily_bars_instruments() == {INSTRUMENT_1, INSTRUMENT_2}


def test_bars_actual_reports_ohlcv_state_and_limit_hits(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)
    reader = _reader(root)

    items = reader.bars(INSTRUMENT_1, DATES[0], DATES[-1], "actual")
    assert [item["trade_date"] for item in items] == [str(day) for day in DATES]
    assert items[2]["limit_hit"] == "upper"
    assert items[3]["limit_hit"] == "lower"
    assert items[0]["limit_hit"] == "none"
    assert items[0]["open"] == items[0]["close"]
    assert isinstance(items[0]["volume"], int)
    assert items[0]["trading_status"] == "trading"
    assert items[0]["is_st"] is False
    assert items[0]["adjustment_factor"] is None

    suspended = reader.bars(INSTRUMENT_2, DATES[0], DATES[-1], "actual")
    assert [item["trading_status"] for item in suspended][2] == "suspended"
    assert suspended[0]["is_st"] is True


def test_bars_qfq_joins_volume_and_records_policy(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)
    reader = _reader(root)

    items = reader.bars(INSTRUMENT_1, DATES[0], DATES[-1], "qfq")
    assert len(items) == len(DATES)
    assert items[0]["adjustment_policy"] == "qfq"
    assert items[0]["adjustment_factor"] == "1.0000000000"
    assert items[0]["volume"] == 1200
    assert items[0]["turnover"] is not None


def test_bars_reject_outside_snapshot_window_and_unknown_instrument(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)
    reader = _reader(root)

    try:
        reader.bars(INSTRUMENT_1, date(2023, 12, 1), DATES[-1], "actual")
        raise AssertionError("expected OUTSIDE_SNAPSHOT_RANGE")
    except SnapshotReadError as error:
        assert error.code == "OUTSIDE_SNAPSHOT_RANGE"

    try:
        reader.bars("missing.SSE", DATES[0], DATES[-1], "actual")
        raise AssertionError("expected INSTRUMENT_NOT_IN_SNAPSHOT")
    except SnapshotReadError as error:
        assert error.code == "INSTRUMENT_NOT_IN_SNAPSHOT"


def test_bars_reject_unavailable_adjustment_policy(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)
    reader = _reader(root)

    try:
        reader.bars(INSTRUMENT_1, DATES[0], DATES[-1], "hfq")
        raise AssertionError("expected ADJUSTMENT_POLICY_UNAVAILABLE")
    except SnapshotReadError as error:
        assert error.code == "ADJUSTMENT_POLICY_UNAVAILABLE"


def test_reader_detects_data_tampering(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)
    part = next(path for path in root.rglob("part-*.parquet")
                if "dataset=daily_bars" in str(path))
    part.write_bytes(b"tampered")
    reader = _reader(root)

    try:
        reader.bars(INSTRUMENT_1, DATES[0], DATES[-1], "actual")
        raise AssertionError("expected SNAPSHOT_INTEGRITY_FAILED")
    except SnapshotReadError as error:
        assert error.code == "SNAPSHOT_INTEGRITY_FAILED"


def test_reader_detects_snapshot_manifest_tampering(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)
    path = root / "snapshots" / f"snapshot={SNAPSHOT_ID}" / "manifest.json"
    payload = path.read_bytes() + b"\n"
    path.write_bytes(payload)
    reader = _reader(root)

    try:
        reader.bars(INSTRUMENT_1, DATES[0], DATES[-1], "actual")
        raise AssertionError("expected SNAPSHOT_INTEGRITY_FAILED")
    except SnapshotReadError as error:
        assert error.code == "SNAPSHOT_INTEGRITY_FAILED"


def test_partition_pruning_window_logic() -> None:
    assert _partition_overlaps("silver/.../year=2024/month=01/part-0.parquet",
                               date(2024, 1, 2), date(2024, 1, 31)) is True
    assert _partition_overlaps("silver/.../year=2024/month=01/part-0.parquet",
                               date(2024, 3, 1), date(2024, 3, 31)) is False
    assert _partition_overlaps("silver/.../year=2024/month=01/part-0.parquet",
                               date(2023, 12, 1), date(2024, 1, 15)) is True
    assert _partition_overlaps("silver/instruments/part-0.parquet",
                               date(2024, 1, 2), date(2024, 1, 31)) is True


def test_bars_api_endpoint(tmp_path: Path) -> None:
    root = tmp_path / "data"
    build_snapshot(root)

    async def scenario() -> None:
        repository = InMemoryControlRepository()
        repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        repository.register_snapshot({
            "data_snapshot_id": SNAPSHOT_ID, "status": "published",
            "start_date": DATES[0], "end_date": DATES[-1],
            "created_at_utc": datetime.now(UTC),
            "manifest": (
                root / "snapshots" / f"snapshot={SNAPSHOT_ID}" / "manifest.json"
            ).read_text(encoding="utf-8"),
        })
        settings = Settings(environment="test", local_data_root=root)
        app = create_app(settings, repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            response = await client.get(
                f"/api/v1/data/snapshots/{SNAPSHOT_ID}/bars",
                params={"instrument_id": INSTRUMENT_1},
            )
            assert response.status_code == 200
            body = response.json()
            assert len(body["items"]) == len(DATES)
            assert body["instrument"]["is_st"] is False
            assert body["price"] == "actual"
            missing = await client.get(
                f"/api/v1/data/snapshots/{SNAPSHOT_ID}/bars",
                params={"instrument_id": INSTRUMENT_1, "start_date": "2023-01-01"},
            )
            assert missing.status_code == 422
            not_found = await client.get(
                "/api/v1/data/snapshots/missing/bars",
                params={"instrument_id": INSTRUMENT_1},
            )
            assert not_found.status_code == 404
            bad_price = await client.get(
                f"/api/v1/data/snapshots/{SNAPSHOT_ID}/bars",
                params={"instrument_id": INSTRUMENT_1, "price": "split"},
            )
            assert bad_price.status_code == 422

    asyncio.run(scenario())


def test_snapshot_instruments_with_bars_filters_to_covered_set(
    tmp_path: Path, monkeypatch: object
) -> None:
    from pytest import MonkeyPatch

    assert isinstance(monkeypatch, MonkeyPatch)
    root = tmp_path / "data"
    build_snapshot(root)

    async def scenario() -> None:
        repository = InMemoryControlRepository()
        repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        repository.register_snapshot({
            "data_snapshot_id": SNAPSHOT_ID, "status": "published",
            "start_date": DATES[0], "end_date": DATES[-1],
            "created_at_utc": datetime.now(UTC),
            "manifest": (
                root / "snapshots" / f"snapshot={SNAPSHOT_ID}" / "manifest.json"
            ).read_text(encoding="utf-8"),
        })
        no_bars = "00000000-0000-7000-8000-000000000099"
        monkeypatch.setattr(
            repository, "snapshot_instruments",
            lambda snapshot_id: [
                {"instrument_id": INSTRUMENT_1, "asset_type": "equity", "name": "a",
                 "exchange": "SSE", "local_code": "600000"},
                {"instrument_id": INSTRUMENT_2, "asset_type": "etf", "name": "b",
                 "exchange": "SSE", "local_code": "510300"},
                {"instrument_id": no_bars, "asset_type": "equity", "name": "c",
                 "exchange": "SSE", "local_code": "999999"},
            ],
        )
        settings = Settings(environment="test", local_data_root=root)
        app = create_app(settings, repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            all_items = await client.get(f"/api/v1/data/snapshots/{SNAPSHOT_ID}/instruments")
            assert all_items.status_code == 200
            assert all_items.json()["scope"] == "all"
            assert all_items.json()["total"] == 3
            filtered = await client.get(
                f"/api/v1/data/snapshots/{SNAPSHOT_ID}/instruments",
                params={"with_bars": "true"},
            )
            assert filtered.status_code == 200
            body = filtered.json()
            assert body["scope"] == "with_bars"
            assert body["total"] == 2
            assert {item["local_code"] for item in body["items"]} == {"600000", "510300"}

    asyncio.run(scenario())
