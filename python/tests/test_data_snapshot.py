from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pyarrow as pa
import pytest

from quant.data.metadata import InMemoryMetadataRepository
from quant.data.models import DatasetName, QualityReport
from quant.data.normalization import content_fingerprint
from quant.data.schemas import schema_for
from quant.data.snapshots import REQUIRED_SNAPSHOT_DATASETS, DataSnapshotService
from quant.data.storage import DataLakePublisher

TODAY = date(2024, 1, 2)
NOW = datetime(2024, 1, 2, tzinfo=UTC)
INSTRUMENT_ID = "00000000-0000-7000-8000-000000000001"


def _row(dataset: DatasetName) -> dict[str, object]:
    common = {"source": "fixture", "ingested_at_utc": NOW}
    if dataset == DatasetName.INSTRUMENTS:
        return {
            "instrument_id": INSTRUMENT_ID,
            "exchange": "SSE",
            "local_code": "510300",
            "name": "沪深300ETF",
            "asset_type": "etf",
            "listed_date": TODAY,
            "delisted_date": None,
            "is_st": False,
            **common,
        }
    if dataset == DatasetName.TRADE_CALENDAR:
        return {"exchange": "SSE", "trade_date": TODAY, "is_open": True, **common}
    if dataset == DatasetName.DAILY_BARS:
        return {
            "instrument_id": INSTRUMENT_ID,
            "exchange": "SSE",
            "asset_type": "etf",
            "trade_date": TODAY,
            "open": Decimal("3.5000"),
            "high": Decimal("3.6000"),
            "low": Decimal("3.4000"),
            "close": Decimal("3.5500"),
            "prev_close": Decimal("3.5000"),
            "volume": 100000,
            "turnover": Decimal("355000.0000"),
            "source_revision": None,
            **common,
        }
    if dataset == DatasetName.ADJUSTED_DAILY_BARS:
        return {
            "instrument_id": INSTRUMENT_ID,
            "exchange": "SSE",
            "asset_type": "etf",
            "trade_date": TODAY,
            "open": Decimal("3.5000"),
            "high": Decimal("3.6000"),
            "low": Decimal("3.4000"),
            "close": Decimal("3.5500"),
            "adjustment_factor": Decimal("1.0000000000"),
            "adjustment_policy": "qfq",
            "source_data_version": "daily",
            "factor_data_version": "factor",
        }
    if dataset == DatasetName.TRADING_STATUS:
        return {
            "instrument_id": INSTRUMENT_ID,
            "exchange": "SSE",
            "asset_type": "etf",
            "trade_date": TODAY,
            "status": "trading",
            **common,
        }
    if dataset == DatasetName.PRICE_LIMITS:
        return {
            "instrument_id": INSTRUMENT_ID,
            "exchange": "SSE",
            "asset_type": "etf",
            "trade_date": TODAY,
            "upper_limit": Decimal("3.8500"),
            "lower_limit": Decimal("3.1500"),
            "rule_version": "cn-2024",
            **common,
        }
    raise AssertionError(dataset)


def _publish_required(tmp_path):
    repository = InMemoryMetadataRepository()
    publisher = DataLakePublisher(tmp_path, repository)
    versions: dict[DatasetName, str] = {}
    for dataset in sorted(REQUIRED_SNAPSHOT_DATASETS, key=lambda item: item.value):
        row = _row(dataset)
        table = pa.Table.from_pylist([row], schema=schema_for(dataset))
        fingerprint = content_fingerprint([row])
        quality = QualityReport(
            result="passed", findings=(), row_count=1, content_fingerprint=fingerprint
        )
        manifest = publisher.publish(
            dataset=dataset,
            table=table,
            quality_report=quality,
            sources=("fixture",),
            source_query_window={"start_date": TODAY.isoformat(), "end_date": TODAY.isoformat()},
            producer_git_sha="fixture",
            producer_code_hash="fixture",
            request_key=f"request-{dataset.value}",
            series_key=f"series-{dataset.value}",
        )
        versions[dataset] = manifest.data_version
    return repository, versions


def test_snapshot_locks_and_verifies_required_versions(tmp_path) -> None:
    repository, versions = _publish_required(tmp_path)
    service = DataSnapshotService(tmp_path, repository)

    snapshot = service.create(versions, start_date=TODAY, end_date=TODAY)

    assert repository.get_snapshot(snapshot.data_snapshot_id) == snapshot
    assert service.verify(snapshot) == []
    assert {item.dataset for item in snapshot.members} == REQUIRED_SNAPSHOT_DATASETS


def test_snapshot_rejects_missing_member_and_detects_tampering(tmp_path) -> None:
    repository, versions = _publish_required(tmp_path)
    service = DataSnapshotService(tmp_path, repository)
    incomplete = dict(versions)
    incomplete.pop(DatasetName.ADJUSTED_DAILY_BARS)

    with pytest.raises(ValueError, match="missing required datasets"):
        service.create(incomplete, start_date=TODAY, end_date=TODAY)

    without_market_state = service.create(versions, start_date=TODAY, end_date=TODAY)
    assert {item.dataset for item in without_market_state.members} == REQUIRED_SNAPSHOT_DATASETS
    assert service.verify(without_market_state) == []

    snapshot = service.create(versions, start_date=TODAY, end_date=TODAY)
    member = snapshot.members[0]
    (tmp_path / member.manifest_relative_path).write_text("tampered", encoding="utf-8")
    assert service.verify(snapshot) == [f"hash:{member.manifest_relative_path}"]


def test_snapshot_rejects_a_member_without_provable_date_coverage(tmp_path) -> None:
    repository, versions = _publish_required(tmp_path)
    manifest = repository.get(versions[DatasetName.DAILY_BARS])
    assert manifest is not None

    with pytest.raises(ValueError, match="no provable date coverage"):
        DataSnapshotService._validate_member(
            DatasetName.DAILY_BARS,
            manifest.model_copy(update={"min_trade_date": None, "max_trade_date": None}),
            TODAY,
            TODAY,
        )
