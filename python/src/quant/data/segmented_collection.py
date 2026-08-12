"""Stable provider segmentation with Bronze-backed resume checkpoints."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from typing import Any

from quant.data.metadata import MetadataRepository
from quant.data.models import DataBatch, DataTaskRequest, InstrumentRef
from quant.data.provider_timeout import run_with_hard_timeout
from quant.data.storage import DataLakePublisher


def date_windows(start: date, end: date, days: int = 31) -> tuple[tuple[date, date], ...]:
    if start > end or days < 1:
        raise ValueError("Invalid segment window.")
    result: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        window_end = min(end, cursor + timedelta(days=days - 1))
        result.append((cursor, window_end))
        cursor = window_end + timedelta(days=1)
    return tuple(result)


class SegmentedCollector:
    def __init__(
        self,
        repository: MetadataRepository,
        publisher: DataLakePublisher,
        timeout_seconds: float,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.timeout_seconds = timeout_seconds

    def collect(
        self,
        request: DataTaskRequest,
        task_id: str,
        instruments: Sequence[InstrumentRef],
        start: date,
        end: date,
        target: Callable[..., DataBatch[Any]],
        **kwargs: Any,
    ) -> DataBatch[Any]:
        batches: list[DataBatch[Any]] = []
        for instrument in sorted(
            instruments, key=lambda item: (item.exchange.value, item.local_code)
        ):
            for window_start, window_end in date_windows(start, end):
                segment_key = self._segment_key(instrument, window_start, window_end, kwargs)
                segment_id, checkpoint = self.repository.begin_segment(task_id, segment_key)
                if checkpoint is not None:
                    relative = str(checkpoint["bronze_relative_path"])
                    batches.append(self.publisher.load_bronze_batch(relative))
                    continue
                try:
                    batch = run_with_hard_timeout(
                        target,
                        self.timeout_seconds,
                        [instrument],
                        window_start,
                        window_end,
                        **kwargs,
                    ).model_copy(update={"task_id": task_id, "segment_id": segment_id})
                    bronze = self.publisher.write_bronze(batch)
                    relative = bronze.relative_to(self.publisher.local_root).as_posix()
                    self.repository.finish_segment(
                        segment_id,
                        "completed",
                        {"bronze_relative_path": relative},
                        hashlib.sha256(bronze.read_bytes()).hexdigest(),
                    )
                    batches.append(batch)
                except Exception:
                    self.repository.finish_segment(segment_id, "failed", {}, None)
                    raise
        return self._merge(request, batches)

    @staticmethod
    def _segment_key(
        instrument: InstrumentRef,
        start: date,
        end: date,
        kwargs: dict[str, Any],
    ) -> str:
        payload = {
            "instrument": instrument.model_dump(mode="json"),
            "start": start.isoformat(),
            "end": end.isoformat(),
            "parameters": kwargs,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    @staticmethod
    def _merge(request: DataTaskRequest, batches: list[DataBatch[Any]]) -> DataBatch[Any]:
        if not batches:
            raise ValueError("Segmented collection produced no batches.")
        first = batches[0]
        fingerprints = sorted(batch.source_schema_fingerprint for batch in batches)
        endpoints = "|".join(sorted({batch.endpoint for batch in batches}))
        return DataBatch[Any](
            provider_id=first.provider_id,
            dataset=request.dataset,
            endpoint=endpoints,
            request_parameters={
                "start_date": request.start_date.isoformat() if request.start_date else "",
                "end_date": request.end_date.isoformat() if request.end_date else "",
                "instruments": ",".join(request.instruments),
                **request.parameters,
            },
            source_schema_fingerprint=hashlib.sha256("|".join(fingerprints).encode()).hexdigest(),
            records=tuple(record for batch in batches for record in batch.records),
            raw_records=tuple(row for batch in batches for row in batch.raw_records),
            task_id=first.task_id,
            warnings=tuple(warning for batch in batches for warning in batch.warnings),
        )
