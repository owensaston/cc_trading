"""Disposable PostgreSQL repository and immutability smoke test."""

from datetime import UTC, date, datetime

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from uuid6 import uuid7

from quant.config import get_settings
from quant.data.metadata import SqlAlchemyMetadataRepository
from quant.data.models import (
    DatasetManifest,
    DatasetName,
    QualityReport,
)


def main() -> None:
    repository = SqlAlchemyMetadataRepository(get_settings().database_url)
    fingerprint = "0" * 64
    quality = QualityReport(
        result="passed",
        findings=(),
        row_count=1,
        content_fingerprint=fingerprint,
    )
    version_id = str(uuid7())
    manifest = DatasetManifest(
        dataset=DatasetName.TRADE_CALENDAR,
        data_version=version_id,
        status="published",
        source=("smoke",),
        source_query_window={"start_date": "2024-01-02", "end_date": "2024-01-02"},
        canonical_schema_version="trade-calendar/1.0",
        created_at_utc=datetime.now(UTC),
        published_at_utc=datetime.now(UTC),
        producer_git_sha="smoke",
        producer_code_hash="1" * 64,
        row_count=1,
        instrument_count=0,
        min_trade_date=date(2024, 1, 2),
        max_trade_date=date(2024, 1, 2),
        files=(),
        quality_report=quality,
        archive_status="not_configured",
    )
    repository.save(manifest)
    loaded = repository.find_by_fingerprint(DatasetName.TRADE_CALENDAR.value, fingerprint)
    if loaded is None or loaded.data_version != version_id:
        raise RuntimeError("Published manifest could not be read back.")

    try:
        with repository.engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE dataset_versions SET row_count = 2 "
                    "WHERE data_version = :version_id"
                ),
                {"version_id": version_id},
            )
    except DBAPIError:
        pass
    else:
        raise RuntimeError("Published-version immutability trigger did not reject an update.")


if __name__ == "__main__":
    main()
