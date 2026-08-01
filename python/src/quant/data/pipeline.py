"""Application service for collect-normalize-validate-publish data runs."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

from quant.data.metadata import MetadataRepository
from quant.data.models import (
    DataBatch,
    DatasetManifest,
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
    ) -> DatasetManifest:
        self.publisher.write_bronze(batch)
        table, fingerprint = normalize_batch(batch, self.repository.resolve_instrument)
        previous = self.repository.latest(batch.dataset.value)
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
        manifest = self.publisher.publish(
            dataset=batch.dataset,
            table=table,
            quality_report=quality,
            sources=(batch.provider_id,),
            source_query_window=batch.request_parameters,
            producer_git_sha=_git_sha(),
            producer_code_hash=_code_hash(),
        )
        self.repository.record_task(
            batch.dataset.value,
            batch.provider_id,
            fingerprint,
            "completed" if manifest.status == "published" else "failed",
        )
        return manifest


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
