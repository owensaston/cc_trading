from __future__ import annotations

import os
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq
from pytest import MonkeyPatch

from quant.data.metadata import InMemoryMetadataRepository
from quant.data.models import (
    AdjustmentFactorRecord,
    AssetType,
    DailyBarSourceRecord,
    DataBatch,
    DatasetName,
    Exchange,
    InstrumentRecord,
    TradeCalendarRecord,
)
from quant.data.pipeline import DataIngestionService
from quant.data.storage import DataLakePublisher, atomic_replace


def test_atomic_replace_retries_a_transient_windows_lock(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.write_text("ready", encoding="utf-8")
    original = os.replace
    calls = 0

    def transient_replace(first: Path, second: Path) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PermissionError("scanner lock")
        original(first, second)

    monkeypatch.setattr("quant.data.storage.os.replace", transient_replace)
    monkeypatch.setattr("quant.data.storage.time.sleep", lambda _: None)
    atomic_replace(source, target)

    assert calls == 2
    assert target.read_text(encoding="utf-8") == "ready"


def daily_batch(*, invalid_ohlc: bool = False) -> DataBatch[DailyBarSourceRecord]:
    return DataBatch(
        provider_id="fixture",
        dataset=DatasetName.DAILY_BARS,
        endpoint="fixture_daily_bars",
        requested_at_utc=datetime(2024, 2, 1, tzinfo=UTC),
        received_at_utc=datetime.now(UTC),
        request_parameters={"start_date": "2024-01-02", "end_date": "2024-01-03"},
        source_schema_fingerprint="fixture-schema-v1",
        records=(
            DailyBarSourceRecord(
                local_code="600000",
                exchange=Exchange.SSE,
                asset_type=AssetType.EQUITY,
                trade_date=date(2024, 1, 2),
                open=Decimal("10.0000"),
                high=Decimal("9.0000") if invalid_ohlc else Decimal("10.5000"),
                low=Decimal("9.9000"),
                close=Decimal("10.2000"),
                prev_close=Decimal("9.9800"),
                volume=Decimal("10"),
                turnover=Decimal("10200.0000"),
                volume_unit="lots",
            ),
        ),
    )


def test_pipeline_publishes_parquet_and_reuses_identical_content(tmp_path) -> None:
    repository = InMemoryMetadataRepository()
    publisher = DataLakePublisher(tmp_path / "lake", repository)
    service = DataIngestionService(repository, publisher)

    first = service.ingest(daily_batch(), known_trade_dates={date(2024, 1, 2)})
    second = service.ingest(daily_batch(), known_trade_dates={date(2024, 1, 2)})

    assert first.status == "published"
    assert second.data_version == first.data_version
    assert len(repository.list_versions()) == 1
    assert publisher.verify(first) == []
    table = pq.ParquetFile(tmp_path / "lake" / first.files[0].relative_path).read()
    assert table.column("volume")[0].as_py() == 1000
    assert first.survivorship_bias_status == "unresolved"


def test_bad_data_is_quarantined_and_not_published(tmp_path) -> None:
    repository = InMemoryMetadataRepository()
    publisher = DataLakePublisher(tmp_path / "lake", repository)
    service = DataIngestionService(repository, publisher)

    manifest = service.ingest(daily_batch(invalid_ohlc=True))

    assert manifest.status == "quarantined"
    assert manifest.published_at_utc is None
    assert not manifest.quality_report.publishable
    assert "quarantine" in manifest.files[0].relative_path


def test_configured_nas_receives_hash_verified_copy(tmp_path) -> None:
    repository = InMemoryMetadataRepository()
    publisher = DataLakePublisher(
        tmp_path / "lake", repository, nas_root=tmp_path / "nas"
    )
    manifest = DataIngestionService(repository, publisher).ingest(daily_batch())

    # Archive state is recorded independently so the immutable manifest is unchanged.
    assert manifest.archive_status == "pending"
    for item in manifest.files:
        assert (tmp_path / "nas" / item.relative_path).is_file()


def test_pipeline_normalizes_reference_datasets(tmp_path) -> None:
    repository = InMemoryMetadataRepository()
    service = DataIngestionService(
        repository, DataLakePublisher(tmp_path / "lake", repository)
    )
    common = {
        "provider_id": "fixture",
        "endpoint": "fixture",
        "source_schema_fingerprint": "fixture-v1",
    }
    instruments = DataBatch(
        dataset=DatasetName.INSTRUMENTS,
        records=(
            InstrumentRecord(
                local_code="600000",
                name="浦发银行",
                exchange=Exchange.SSE,
                asset_type=AssetType.EQUITY,
                listed_date=date(1999, 11, 10),
            ),
        ),
        **common,
    )
    calendar = DataBatch(
        dataset=DatasetName.TRADE_CALENDAR,
        records=(TradeCalendarRecord(exchange=Exchange.SSE, trade_date=date(2024, 1, 2)),),
        **common,
    )
    factors = DataBatch(
        dataset=DatasetName.ADJUSTMENT_FACTORS,
        records=(
            AdjustmentFactorRecord(
                local_code="600000",
                exchange=Exchange.SSE,
                effective_date=date(2024, 1, 2),
                factor=Decimal("0.5000000000"),
                factor_type="qfq",
            ),
        ),
        **common,
    )

    manifests = [service.ingest(batch) for batch in (instruments, calendar, factors)]

    assert [item.status for item in manifests] == ["published", "published", "published"]
    assert [item.dataset for item in manifests] == [
        DatasetName.INSTRUMENTS,
        DatasetName.TRADE_CALENDAR,
        DatasetName.ADJUSTMENT_FACTORS,
    ]
