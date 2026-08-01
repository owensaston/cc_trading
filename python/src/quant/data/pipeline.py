"""Application service for collect-normalize-validate-publish data runs."""

from __future__ import annotations

import hashlib
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

from quant.data.metadata import MetadataRepository
from quant.data.models import (
    DataBatch,
    DatasetManifest,
    DataTaskRequest,
    QualityFinding,
    QualitySeverity,
)
from quant.data.normalization import normalize_batch
from quant.data.quality import validate_table
from quant.data.storage import DataLakePublisher


class DataIngestionService:
    def __init__(
        self,
        repository: MetadataRepository,
        publisher: DataLakePublisher,
        *,
        warning_drop_ratio: float = 0.05,
        error_drop_ratio: float = 0.20,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.warning_drop_ratio = warning_drop_ratio
        self.error_drop_ratio = error_drop_ratio

    def ingest(
        self,
        batch: DataBatch[Any],
        *,
        known_trade_dates: set[Any] | None = None,
        request: DataTaskRequest | None = None,
        task_id: str | None = None,
    ) -> DatasetManifest:
        instrument_codes = tuple(sorted(_instrument_codes(batch)))
        request = request or DataTaskRequest(
            provider_id=batch.provider_id,
            dataset=batch.dataset,
            start_date=_optional_date(batch.request_parameters.get("start_date")),
            end_date=_optional_date(batch.request_parameters.get("end_date")),
            instruments=instrument_codes,
            parameters=batch.request_parameters,
        )
        task_id = task_id or self.repository.begin_task(request)
        self.repository.update_task_status(task_id, "validating")
        batch = batch.model_copy(update={"task_id": batch.task_id or task_id})
        self.publisher.write_bronze(batch)
        table, fingerprint = normalize_batch(batch, self.repository.resolve_instrument)
        previous = self.repository.latest(batch.dataset.value, request.request_key)
        quality = validate_table(
            batch.dataset,
            table,
            fingerprint,
            known_trade_dates=known_trade_dates,
            previous_row_count=previous.row_count if previous is not None else None,
            warning_drop_ratio=self.warning_drop_ratio,
            error_drop_ratio=self.error_drop_ratio,
        )
        if batch.warnings:
            findings = quality.findings + tuple(
                QualityFinding(
                    rule="provider_coverage_warning",
                    severity=QualitySeverity.WARNING,
                    message=warning,
                )
                for warning in batch.warnings
            )
            quality = quality.model_copy(update={"findings": findings})
        if self.repository.observe_source_schema(
            batch.provider_id,
            batch.dataset.value,
            batch.endpoint,
            batch.source_schema_fingerprint,
        ):
            findings = (
                *quality.findings,
                QualityFinding(
                    rule="source_schema_drift",
                    severity=QualitySeverity.ERROR,
                    message="Provider source schema changed and requires adapter review.",
                ),
            )
            quality = quality.model_copy(update={"result": "failed", "findings": findings})
        self.repository.update_task_status(task_id, "publishing")
        manifest = self.publisher.publish(
            dataset=batch.dataset,
            table=table,
            quality_report=quality,
            sources=(batch.provider_id,),
            source_query_window=batch.request_parameters,
            producer_git_sha=_git_sha(),
            producer_code_hash=_code_hash(),
            request_key=request.request_key,
            series_key=request.request_key,
        )
        self.repository.finish_task(
            task_id,
            "completed" if manifest.status == "published" else "quarantined",
            fingerprint,
            manifest.data_version,
        )
        return manifest


def _instrument_codes(batch: DataBatch[Any]) -> set[str]:
    codes: set[str] = set()
    for record in batch.records:
        payload = record if isinstance(record, dict) else record.model_dump()
        local_code = payload.get("local_code")
        if local_code is not None:
            codes.add(str(local_code))
    return codes


def _optional_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _git_sha() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _code_hash() -> str:
    digest = hashlib.sha256()
    for path in (Path(__file__), Path(__file__).with_name("normalization.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()
