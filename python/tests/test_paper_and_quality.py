from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from quant.control.repository import InMemoryControlRepository
from quant.data.metadata import InMemoryMetadataRepository
from quant.data.models import (
    DatasetManifest,
    DatasetName,
    PublishedFile,
    QualityReport,
)
from quant.data.reconciliation import reconcile_versions
from quant.portfolio.models import PortfolioMember


def test_paper_account_is_singleton_and_binds_only_one_portfolio() -> None:
    repository = InMemoryControlRepository()
    first = repository.get_or_create_paper_account("owner-1")
    second = repository.get_or_create_paper_account("owner-1")

    assert first["account_id"] == second["account_id"]
    assert first["initial_cash"] == "200000.0000"
    repository.bind_paper_account("owner-1", first["account_id"], "portfolio-1")
    try:
        repository.bind_paper_account("owner-1", first["account_id"], "portfolio-2")
    except ValueError as error:
        assert str(error) == "PAPER_ACCOUNT_ALREADY_BOUND"
    else:
        raise AssertionError("a Paper account must not be rebound")


def test_paper_member_requires_fixed_target_provenance() -> None:
    member = PortfolioMember(
        strategy_version_id="strategy-version-1",
        mode="paper",
        target_weight=Decimal("0.5000000000"),
        source_experiment_id="experiment-1",
        data_snapshot_id="snapshot-1",
        target_artifact_sha256="a" * 64,
    )
    assert member.source_experiment_id == "experiment-1"


def test_reconciliation_blocks_critical_price_conflict(tmp_path: Path) -> None:
    repository = InMemoryMetadataRepository()
    primary = _publish_daily_manifest(tmp_path, repository, "primary", Decimal("10.0000"))
    secondary = _publish_daily_manifest(tmp_path, repository, "secondary", Decimal("10.0100"))

    report = reconcile_versions(
        tmp_path,
        repository,
        dataset=DatasetName.DAILY_BARS,
        primary_version_id=primary.data_version,
        secondary_version_id=secondary.data_version,
        start_date=date(2024, 1, 2),
        end_date=date(2024, 1, 2),
    )

    assert report.status == "blocked"
    assert report.critical_conflict_count == 1
    assert report.findings[0].row_key.endswith("2024-01-02")
    assert report.findings[0].field == "close"


def _publish_daily_manifest(
    root: Path,
    repository: InMemoryMetadataRepository,
    version: str,
    close: Decimal,
) -> DatasetManifest:
    directory = root / "files" / version
    directory.mkdir(parents=True)
    file_path = directory / "daily.parquet"
    table = pa.Table.from_pylist(
        [
            {
                "instrument_id": "510300.SSE",
                "trade_date": date(2024, 1, 2),
                "open": Decimal("10.0000"),
                "high": Decimal("10.1000"),
                "low": Decimal("9.9000"),
                "close": close,
                "volume": 100,
                "turnover": Decimal("1000.0000"),
            }
        ]
    )
    pq.write_table(table, file_path)
    manifest = DatasetManifest(
        dataset=DatasetName.DAILY_BARS,
        data_version=version,
        status="published",
        source=("test",),
        source_query_window={"start_date": "2024-01-02", "end_date": "2024-01-02"},
        canonical_schema_version="daily-bars/1.0",
        created_at_utc=datetime(2024, 1, 2, tzinfo=UTC),
        published_at_utc=datetime(2024, 1, 2, tzinfo=UTC),
        producer_git_sha="test",
        producer_code_hash="test",
        row_count=1,
        instrument_count=1,
        min_trade_date=date(2024, 1, 2),
        max_trade_date=date(2024, 1, 2),
        files=(
            PublishedFile(
                relative_path=file_path.relative_to(root).as_posix(),
                sha256=hashlib.sha256(file_path.read_bytes()).hexdigest(),
                row_count=1,
                size_bytes=file_path.stat().st_size,
            ),
        ),
        quality_report=QualityReport(
            result="passed", findings=(), row_count=1, content_fingerprint=f"fp-{version}"
        ),
        archive_status="not_configured",
    )
    manifest_path = (
        root / "manifests" / f"dataset={DatasetName.DAILY_BARS.value}" / f"version={version}"
    )
    manifest_path.mkdir(parents=True)
    payload = json.dumps(manifest.model_dump(mode="json"), sort_keys=True).encode()
    (manifest_path / "manifest.json").write_bytes(payload)
    (manifest_path / "manifest.sha256").write_text(
        hashlib.sha256(payload).hexdigest() + "  manifest.json\n", encoding="ascii"
    )
    repository.save(manifest)
    return manifest
