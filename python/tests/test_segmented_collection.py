from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from quant.data.metadata import InMemoryMetadataRepository
from quant.data.models import (
    AssetType,
    DailyBarSourceRecord,
    DataBatch,
    DatasetName,
    DataTaskRequest,
    Exchange,
    InstrumentRef,
)
from quant.data.segmented_collection import SegmentedCollector, date_windows
from quant.data.storage import DataLakePublisher


def _collect_segment(
    instruments: list[InstrumentRef], start: date, end: date
) -> DataBatch[DailyBarSourceRecord]:
    instrument = instruments[0]
    return DataBatch(
        provider_id="fixture",
        dataset=DatasetName.DAILY_BARS,
        endpoint="fixture",
        requested_at_utc=datetime(2024, 1, 1, tzinfo=UTC),
        received_at_utc=datetime(2024, 1, 1, tzinfo=UTC),
        request_parameters={"start_date": start.isoformat(), "end_date": end.isoformat()},
        source_schema_fingerprint="schema-v1",
        records=(
            DailyBarSourceRecord(
                local_code=instrument.local_code,
                exchange=instrument.exchange,
                asset_type=instrument.asset_type,
                trade_date=start,
                open=Decimal("10.0000"),
                high=Decimal("10.1000"),
                low=Decimal("9.9000"),
                close=Decimal("10.0000"),
                volume=Decimal("100"),
                turnover=Decimal("100000.0000"),
                volume_unit="shares",
            ),
        ),
        raw_records=({"raw_extra": "preserved"},),
    )


def _must_not_collect(*args: object, **kwargs: object) -> DataBatch[DailyBarSourceRecord]:
    del args, kwargs
    raise AssertionError("completed segment should be restored from Bronze")


def _collect_segment_by_name(*args: object, **kwargs: object) -> DataBatch[DailyBarSourceRecord]:
    reference = args[0][0]
    del kwargs
    assert isinstance(reference, InstrumentRef)
    batch = _collect_segment([reference], date(2024, 1, 1), date(2024, 1, 1))
    endpoint = "fund_etf_hist_sina" if reference.asset_type == AssetType.ETF else "stock_zh_a_daily"
    return batch.model_copy(update={"endpoint": endpoint})


def test_date_windows_are_stable_and_segment_resume_reads_bronze(tmp_path) -> None:
    assert date_windows(date(2024, 1, 1), date(2024, 2, 2), 31) == (
        (date(2024, 1, 1), date(2024, 1, 31)),
        (date(2024, 2, 1), date(2024, 2, 2)),
    )
    repository = InMemoryMetadataRepository()
    publisher = DataLakePublisher(tmp_path, repository)
    collector = SegmentedCollector(repository, publisher, 5)
    instrument = InstrumentRef(
        local_code="600000", exchange=Exchange.SSE, asset_type=AssetType.EQUITY
    )
    request = DataTaskRequest(
        provider_id="fixture",
        dataset=DatasetName.DAILY_BARS,
        start_date=date(2024, 1, 1),
        end_date=date(2024, 1, 2),
        instruments=("600000.SSE:equity",),
    )
    task_id = repository.begin_task(request)

    first = collector.collect(
        request, task_id, [instrument], date(2024, 1, 1), date(2024, 1, 2), _collect_segment
    )
    resumed = collector.collect(
        request, task_id, [instrument], date(2024, 1, 1), date(2024, 1, 2), _must_not_collect
    )

    assert len(first.records) == len(resumed.records) == 1
    assert isinstance(resumed.records[0], DailyBarSourceRecord)
    assert resumed.records[0].trade_date == date(2024, 1, 1)
    assert resumed.raw_records == ({"raw_extra": "preserved"},)
    assert resumed.task_id == task_id

def test_segmented_merge_combines_endpoints_and_records(tmp_path) -> None:
    repository = InMemoryMetadataRepository()
    publisher = DataLakePublisher(tmp_path, repository)
    collector = SegmentedCollector(repository, publisher, 5)
    instrument_a = InstrumentRef(
        local_code="600000", exchange=Exchange.SSE, asset_type=AssetType.EQUITY
    )
    instrument_b = InstrumentRef(
        local_code="510300", exchange=Exchange.SSE, asset_type=AssetType.ETF
    )

    request = DataTaskRequest(
        provider_id="fixture",
        dataset=DatasetName.DAILY_BARS,
        start_date=date(2024, 1, 1),
        end_date=date(2024, 1, 1),
        instruments=("600000.SSE:equity", "510300.SSE:etf"),
    )
    task_id = repository.begin_task(request)
    merged = collector.collect(
        request, task_id, [instrument_a, instrument_b],
        date(2024, 1, 1), date(2024, 1, 1),
        _collect_segment_by_name,
    )

    assert merged.endpoint == "fund_etf_hist_sina|stock_zh_a_daily"
    assert len(merged.records) == 2


def test_invalid_segment_window_is_rejected() -> None:
    with pytest.raises(ValueError, match="Invalid segment window"):
        date_windows(date(2024, 2, 1), date(2024, 1, 1))
