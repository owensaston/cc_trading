"""Metadata repository abstractions and PostgreSQL implementation."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Protocol

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    desc,
    insert,
    select,
)
from sqlalchemy.engine import Connection, Engine
from uuid6 import uuid7

from quant.data.models import (
    DataReconciliationRun,
    DatasetManifest,
    DatasetName,
    DataSnapshotManifest,
    DataTaskRequest,
    InstrumentRef,
)

metadata = MetaData()

instruments_table = Table(
    "instruments",
    metadata,
    Column("instrument_id", String(36), primary_key=True),
    Column("asset_type", String(32), nullable=False),
    Column("name", Text, nullable=True),
    Column("listed_date", Date, nullable=True),
    Column("delisted_date", Date, nullable=True),
    Column("is_st", Boolean, nullable=False, default=False),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
)

instrument_identifiers_table = Table(
    "instrument_identifiers",
    metadata,
    Column("identifier_id", String(36), primary_key=True),
    Column("instrument_id", String(36), ForeignKey("instruments.instrument_id"), nullable=False),
    Column("exchange", String(16), nullable=False),
    Column("local_code", String(32), nullable=False),
    Column("valid_from", Date, nullable=True),
    Column("valid_to", Date, nullable=True),
    UniqueConstraint("exchange", "local_code", "valid_from", name="uq_instrument_identifier"),
)
Index(
    "uq_current_instrument_identifier",
    instrument_identifiers_table.c.exchange,
    instrument_identifiers_table.c.local_code,
    unique=True,
    postgresql_where=instrument_identifiers_table.c.valid_to.is_(None),
)

dataset_versions_table = Table(
    "dataset_versions",
    metadata,
    Column("data_version", String(36), primary_key=True),
    Column("dataset", String(64), nullable=False, index=True),
    Column("status", String(32), nullable=False),
    Column("content_fingerprint", String(64), nullable=False),
    Column("publication_fingerprint", String(64), nullable=False),
    Column("request_key", String(64), nullable=False),
    Column("series_key", String(64), nullable=False),
    Column("schema_version", String(64), nullable=False),
    Column(
        "supersedes_version_id",
        String(36),
        ForeignKey("dataset_versions.data_version"),
        nullable=True,
    ),
    Column("archive_status", String(32), nullable=False),
    Column("row_count", BigInteger, nullable=False),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
    Column("published_at_utc", DateTime(timezone=True), nullable=True),
    Column("manifest", JSON, nullable=False),
    UniqueConstraint("dataset", "publication_fingerprint", name="uq_dataset_publication"),
)

dataset_files_table = Table(
    "dataset_files",
    metadata,
    Column("file_id", String(36), primary_key=True),
    Column("data_version", String(36), ForeignKey("dataset_versions.data_version"), nullable=False),
    Column("relative_path", Text, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("row_count", BigInteger, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    UniqueConstraint("relative_path", name="uq_dataset_file_relative_path"),
)

data_quality_reports_table = Table(
    "data_quality_reports",
    metadata,
    Column("quality_report_id", String(36), primary_key=True),
    Column("data_version", String(36), ForeignKey("dataset_versions.data_version"), nullable=False),
    Column("result", String(16), nullable=False),
    Column("fatal", Boolean, nullable=False),
    Column("report", JSON, nullable=False),
)

data_tasks_table = Table(
    "data_tasks",
    metadata,
    Column("task_id", String(36), primary_key=True),
    Column("idempotency_key", String(128), nullable=False, unique=True),
    Column("request_key", String(64), nullable=False),
    Column("request_payload", JSON, nullable=False),
    Column("dataset", String(64), nullable=False),
    Column("provider", String(64), nullable=False),
    Column("status", String(32), nullable=False),
    Column("error_summary", Text, nullable=True),
    Column("content_fingerprint", String(64), nullable=True),
    Column("data_version", String(36), ForeignKey("dataset_versions.data_version"), nullable=True),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
    Column("updated_at_utc", DateTime(timezone=True), nullable=False),
)

data_task_segments_table = Table(
    "data_task_segments",
    metadata,
    Column("segment_id", String(36), primary_key=True),
    Column("task_id", String(36), ForeignKey("data_tasks.task_id"), nullable=False),
    Column("segment_key", String(128), nullable=False),
    Column("status", String(32), nullable=False),
    Column("checkpoint", JSON, nullable=False),
    Column("content_sha256", String(64), nullable=True),
    Column("error_summary", Text, nullable=True),
    Column("updated_at_utc", DateTime(timezone=True), nullable=False),
    UniqueConstraint("task_id", "segment_key", name="uq_data_task_segment"),
)

source_schema_observations_table = Table(
    "source_schema_observations",
    metadata,
    Column("observation_id", String(36), primary_key=True),
    Column("provider", String(64), nullable=False),
    Column("dataset", String(64), nullable=False),
    Column("endpoint", String(128), nullable=False),
    Column("fingerprint", String(64), nullable=False),
    Column("first_seen_at_utc", DateTime(timezone=True), nullable=False),
    Column("last_seen_at_utc", DateTime(timezone=True), nullable=False),
    UniqueConstraint("provider", "dataset", "endpoint", name="uq_source_schema_endpoint"),
)

data_snapshots_table = Table(
    "data_snapshots",
    metadata,
    Column("data_snapshot_id", String(36), primary_key=True),
    Column("status", String(32), nullable=False),
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
    Column("manifest", JSON, nullable=False),
    Column("quality_status", String(16), nullable=False, server_default="unknown"),
    Column("reconciliation_status", String(16), nullable=False, server_default="unknown"),
    Column("critical_conflict_count", BigInteger, nullable=False, server_default="0"),
    Column("warning_count", BigInteger, nullable=False, server_default="0"),
    Column("quality_report_hash", String(64)),
)

data_snapshot_members_table = Table(
    "data_snapshot_members",
    metadata,
    Column(
        "data_snapshot_id",
        String(36),
        ForeignKey("data_snapshots.data_snapshot_id"),
        nullable=False,
    ),
    Column("dataset", String(64), nullable=False),
    Column("data_version", String(36), ForeignKey("dataset_versions.data_version"), nullable=False),
    UniqueConstraint("data_snapshot_id", "dataset", name="uq_data_snapshot_dataset"),
)

data_reconciliation_runs_table = Table(
    "data_reconciliation_runs",
    metadata,
    Column("reconciliation_id", String(36), primary_key=True),
    Column("dataset", String(64), nullable=False),
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    Column("primary_version_id", String(36), nullable=False),
    Column("secondary_version_id", String(36), nullable=False),
    Column("primary_manifest_sha256", String(64), nullable=False),
    Column("secondary_manifest_sha256", String(64), nullable=False),
    Column("rules_version", String(32), nullable=False),
    Column("compared_row_count", BigInteger, nullable=False),
    Column("critical_conflict_count", BigInteger, nullable=False),
    Column("warning_count", BigInteger, nullable=False),
    Column("result_sha256", String(64), nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
)

data_reconciliation_findings_table = Table(
    "data_reconciliation_findings",
    metadata,
    Column("finding_id", String(36), primary_key=True),
    Column("reconciliation_id", String(36), nullable=False),
    Column("row_key", String(256), nullable=False),
    Column("field", String(64), nullable=False),
    Column("severity", String(16), nullable=False),
    Column("primary_value", Text),
    Column("secondary_value", Text),
    Column("message", Text, nullable=False),
)

dataset_archive_attempts_table = Table(
    "dataset_archive_attempts",
    metadata,
    Column("archive_attempt_id", String(36), primary_key=True),
    Column("data_version", String(36), ForeignKey("dataset_versions.data_version"), nullable=False),
    Column("target", Text, nullable=False),
    Column("status", String(32), nullable=False),
    Column("details", JSON, nullable=False),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
)


def normalize_database_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


class MetadataRepository(Protocol):
    def resolve_instrument(
        self,
        reference: InstrumentRef,
        name: str | None,
        listed_date: date | None,
        delisted_date: date | None,
        is_st: bool,
    ) -> str: ...

    def identifier_for(self, instrument_id: str) -> dict[str, object] | None: ...

    def find_by_fingerprint(self, dataset: str, fingerprint: str) -> DatasetManifest | None: ...

    def find_by_publication(
        self, dataset: str, publication_fingerprint: str
    ) -> DatasetManifest | None: ...

    def latest(self, dataset: str, series_key: str | None = None) -> DatasetManifest | None: ...

    def save(self, manifest: DatasetManifest) -> None: ...

    def get(self, version_id: str) -> DatasetManifest | None: ...

    def list_versions(self, *, include_quarantined: bool = False) -> list[DatasetManifest]: ...

    def record_task(self, dataset: str, provider: str, fingerprint: str, status: str) -> str: ...

    def begin_task(self, request: DataTaskRequest) -> str: ...

    def completed_version(self, request_key: str) -> DatasetManifest | None: ...

    def update_task_status(self, task_id: str, status: str) -> None: ...

    def begin_segment(
        self, task_id: str, segment_key: str
    ) -> tuple[str, dict[str, object] | None]: ...

    def finish_segment(
        self,
        segment_id: str,
        status: str,
        checkpoint: dict[str, object],
        content_sha256: str | None,
    ) -> None: ...

    def finish_task(
        self,
        task_id: str,
        status: str,
        content_fingerprint: str | None,
        version_id: str | None,
    ) -> None: ...

    def save_snapshot(self, snapshot: DataSnapshotManifest) -> None: ...

    def get_snapshot(self, snapshot_id: str) -> DataSnapshotManifest | None: ...

    def record_archive_attempt(
        self, version_id: str, target: str, status: str, details: dict[str, object]
    ) -> None: ...

    def observe_source_schema(
        self, provider: str, dataset: str, endpoint: str, fingerprint: str
    ) -> bool: ...

    def save_reconciliation(self, report: DataReconciliationRun) -> None: ...

    def list_reconciliations(
        self, dataset: DatasetName | None = None
    ) -> list[DataReconciliationRun]: ...

    def get_reconciliation(self, reconciliation_id: str) -> DataReconciliationRun | None: ...


class InMemoryMetadataRepository:
    def __init__(self) -> None:
        self._instruments: dict[tuple[str, str, str], str] = {}
        self._manifests: dict[str, DatasetManifest] = {}
        self._tasks: dict[str, str] = {}
        self._completed_requests: dict[str, str] = {}
        self._segments: dict[tuple[str, str], tuple[str, str, dict[str, object]]] = {}
        self._snapshots: dict[str, DataSnapshotManifest] = {}
        self._schemas: dict[tuple[str, str, str], str] = {}
        self._reconciliations: dict[str, DataReconciliationRun] = {}

    def resolve_instrument(
        self,
        reference: InstrumentRef,
        name: str | None,
        listed_date: date | None,
        delisted_date: date | None,
        is_st: bool,
    ) -> str:
        del name, listed_date, delisted_date, is_st
        if reference.instrument_id is not None:
            return reference.instrument_id
        key = (reference.exchange.value, reference.local_code, reference.asset_type.value)
        return self._instruments.setdefault(key, str(uuid7()))

    def identifier_for(self, instrument_id: str) -> dict[str, object] | None:
        del instrument_id
        return None

    def find_by_fingerprint(self, dataset: str, fingerprint: str) -> DatasetManifest | None:
        return next(
            (
                item
                for item in self._manifests.values()
                if item.dataset.value == dataset
                and item.quality_report.content_fingerprint == fingerprint
            ),
            None,
        )

    def find_by_publication(
        self, dataset: str, publication_fingerprint: str
    ) -> DatasetManifest | None:
        return next(
            (
                item
                for item in self._manifests.values()
                if item.dataset.value == dataset
                and item.publication_fingerprint == publication_fingerprint
            ),
            None,
        )

    def latest(self, dataset: str, series_key: str | None = None) -> DatasetManifest | None:
        matches = [
            item
            for item in self._manifests.values()
            if item.dataset.value == dataset
            and item.status == "published"
            and (series_key is None or item.series_key == series_key)
        ]
        return max(matches, key=lambda item: item.created_at_utc, default=None)

    def save(self, manifest: DatasetManifest) -> None:
        if manifest.data_version in self._manifests:
            raise ValueError("Published versions are immutable.")
        self._manifests[manifest.data_version] = manifest

    def get(self, version_id: str) -> DatasetManifest | None:
        return self._manifests.get(version_id)

    def list_versions(self, *, include_quarantined: bool = False) -> list[DatasetManifest]:
        values = [
            item
            for item in self._manifests.values()
            if include_quarantined or item.status == "published"
        ]
        return sorted(values, key=lambda item: item.created_at_utc, reverse=True)

    def record_task(self, dataset: str, provider: str, fingerprint: str, status: str) -> str:
        del dataset, provider, status
        return self._tasks.setdefault(fingerprint, str(uuid7()))

    def begin_task(self, request: DataTaskRequest) -> str:
        return self._tasks.setdefault(request.request_key, str(uuid7()))

    def completed_version(self, request_key: str) -> DatasetManifest | None:
        version_id = self._completed_requests.get(request_key)
        return self.get(version_id) if version_id is not None else None

    def update_task_status(self, task_id: str, status: str) -> None:
        del task_id, status

    def begin_segment(self, task_id: str, segment_key: str) -> tuple[str, dict[str, object] | None]:
        key = (task_id, segment_key)
        existing = self._segments.get(key)
        if existing is not None and existing[1] == "completed":
            return existing[0], existing[2]
        segment_id = existing[0] if existing is not None else str(uuid7())
        self._segments[key] = (segment_id, "collecting", {})
        return segment_id, None

    def finish_segment(
        self,
        segment_id: str,
        status: str,
        checkpoint: dict[str, object],
        content_sha256: str | None,
    ) -> None:
        del content_sha256
        key = next(key for key, value in self._segments.items() if value[0] == segment_id)
        self._segments[key] = (segment_id, status, checkpoint)

    def finish_task(
        self,
        task_id: str,
        status: str,
        content_fingerprint: str | None,
        version_id: str | None,
    ) -> None:
        del content_fingerprint
        if status == "completed" and version_id is not None:
            request_key = next(
                (key for key, value in self._tasks.items() if value == task_id), None
            )
            if request_key is not None:
                self._completed_requests[request_key] = version_id

    def save_snapshot(self, snapshot: DataSnapshotManifest) -> None:
        if snapshot.data_snapshot_id in self._snapshots:
            raise ValueError("Data snapshots are immutable.")
        self._snapshots[snapshot.data_snapshot_id] = snapshot

    def get_snapshot(self, snapshot_id: str) -> DataSnapshotManifest | None:
        return self._snapshots.get(snapshot_id)

    def record_archive_attempt(
        self, version_id: str, target: str, status: str, details: dict[str, object]
    ) -> None:
        del version_id, target, status, details

    def observe_source_schema(
        self, provider: str, dataset: str, endpoint: str, fingerprint: str
    ) -> bool:
        key = (provider, dataset, endpoint)
        previous = self._schemas.setdefault(key, fingerprint)
        return previous != fingerprint

    def save_reconciliation(self, report: DataReconciliationRun) -> None:
        if report.reconciliation_id in self._reconciliations:
            raise ValueError("DATA_RECONCILIATION_IMMUTABLE")
        self._reconciliations[report.reconciliation_id] = report

    def list_reconciliations(
        self, dataset: DatasetName | None = None
    ) -> list[DataReconciliationRun]:
        values = list(self._reconciliations.values())
        if dataset is not None:
            values = [item for item in values if item.dataset == dataset]
        return sorted(values, key=lambda item: item.created_at_utc, reverse=True)

    def get_reconciliation(self, reconciliation_id: str) -> DataReconciliationRun | None:
        return self._reconciliations.get(reconciliation_id)


class SqlAlchemyMetadataRepository:  # pragma: no cover - PostgreSQL integration suite
    def __init__(self, database_url: str) -> None:
        self.engine: Engine = create_engine(normalize_database_url(database_url), future=True)

    @contextmanager
    def _connection(self) -> Iterator[Connection]:
        with self.engine.begin() as connection:
            yield connection

    def resolve_instrument(
        self,
        reference: InstrumentRef,
        name: str | None,
        listed_date: date | None,
        delisted_date: date | None,
        is_st: bool,
    ) -> str:
        if reference.instrument_id is not None:
            return reference.instrument_id
        with self._connection() as connection:
            identifiers = list(
                connection.execute(
                    select(instrument_identifiers_table.c.instrument_id).where(
                        instrument_identifiers_table.c.exchange == reference.exchange.value,
                        instrument_identifiers_table.c.local_code == reference.local_code,
                    )
                ).scalars()
            )
            if len(identifiers) == 1:
                return str(identifiers[0])
            if len(identifiers) > 1:
                if listed_date is not None:
                    matching = connection.execute(
                        select(instrument_identifiers_table.c.instrument_id).where(
                            instrument_identifiers_table.c.exchange == reference.exchange.value,
                            instrument_identifiers_table.c.local_code == reference.local_code,
                            instrument_identifiers_table.c.valid_from == listed_date,
                        )
                    ).scalar_one_or_none()
                    if matching is not None:
                        return str(matching)
                raise ValueError(
                    "Instrument code is historically ambiguous; provide a stable instrument_id."
                )
            instrument_id = str(uuid7())
            connection.execute(
                insert(instruments_table).values(
                    instrument_id=instrument_id,
                    asset_type=reference.asset_type.value,
                    name=name,
                    listed_date=listed_date,
                    delisted_date=delisted_date,
                    is_st=is_st,
                    created_at_utc=datetime.now(UTC),
                )
            )
            connection.execute(
                insert(instrument_identifiers_table).values(
                    identifier_id=str(uuid7()),
                    instrument_id=instrument_id,
                    exchange=reference.exchange.value,
                    local_code=reference.local_code,
                    valid_from=listed_date,
                    valid_to=delisted_date,
                )
            )
            return instrument_id

    def identifier_for(self, instrument_id: str) -> dict[str, object] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(
                        instruments_table.c.asset_type,
                        instruments_table.c.is_st,
                        instruments_table.c.listed_date,
                        instruments_table.c.delisted_date,
                        instrument_identifiers_table.c.exchange,
                        instrument_identifiers_table.c.local_code,
                    )
                    .select_from(instruments_table)
                    .join(
                        instrument_identifiers_table,
                        instrument_identifiers_table.c.instrument_id
                        == instruments_table.c.instrument_id,
                    )
                    .where(instruments_table.c.instrument_id == instrument_id)
                    .order_by(instrument_identifiers_table.c.valid_from.asc().nulls_first())
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def find_by_fingerprint(self, dataset: str, fingerprint: str) -> DatasetManifest | None:
        with self.engine.connect() as connection:
            payload = connection.execute(
                select(dataset_versions_table.c.manifest).where(
                    dataset_versions_table.c.dataset == dataset,
                    dataset_versions_table.c.content_fingerprint == fingerprint,
                )
            ).scalar_one_or_none()
        return DatasetManifest.model_validate(payload) if payload is not None else None

    def find_by_publication(
        self, dataset: str, publication_fingerprint: str
    ) -> DatasetManifest | None:
        with self.engine.connect() as connection:
            payload = connection.execute(
                select(dataset_versions_table.c.manifest).where(
                    dataset_versions_table.c.dataset == dataset,
                    dataset_versions_table.c.publication_fingerprint == publication_fingerprint,
                )
            ).scalar_one_or_none()
        return DatasetManifest.model_validate(payload) if payload is not None else None

    def latest(self, dataset: str, series_key: str | None = None) -> DatasetManifest | None:
        with self.engine.connect() as connection:
            query = select(dataset_versions_table.c.manifest).where(
                dataset_versions_table.c.dataset == dataset,
                dataset_versions_table.c.status == "published",
            )
            if series_key is not None:
                query = query.where(dataset_versions_table.c.series_key == series_key)
            payload = connection.execute(
                query.order_by(desc(dataset_versions_table.c.created_at_utc)).limit(1)
            ).scalar_one_or_none()
        return DatasetManifest.model_validate(payload) if payload is not None else None

    def save(self, manifest: DatasetManifest) -> None:
        payload = json.loads(manifest.model_dump_json())
        with self._connection() as connection:
            connection.execute(
                insert(dataset_versions_table).values(
                    data_version=manifest.data_version,
                    dataset=manifest.dataset.value,
                    status=manifest.status,
                    content_fingerprint=manifest.quality_report.content_fingerprint,
                    publication_fingerprint=manifest.publication_fingerprint,
                    request_key=manifest.request_key,
                    series_key=manifest.series_key,
                    schema_version=manifest.canonical_schema_version,
                    supersedes_version_id=manifest.supersedes_version_id,
                    archive_status=manifest.archive_status,
                    row_count=manifest.row_count,
                    created_at_utc=manifest.created_at_utc,
                    published_at_utc=manifest.published_at_utc,
                    manifest=payload,
                )
            )
            if manifest.files:
                connection.execute(
                    insert(dataset_files_table),
                    [
                        {
                            "file_id": str(uuid7()),
                            "data_version": manifest.data_version,
                            **file.model_dump(),
                        }
                        for file in manifest.files
                    ],
                )
            connection.execute(
                insert(data_quality_reports_table).values(
                    quality_report_id=str(uuid7()),
                    data_version=manifest.data_version,
                    result=manifest.quality_report.result,
                    fatal=any(
                        item.severity.value == "fatal" for item in manifest.quality_report.findings
                    ),
                    report=json.loads(manifest.quality_report.model_dump_json()),
                )
            )

    def get(self, version_id: str) -> DatasetManifest | None:
        with self.engine.connect() as connection:
            payload = connection.execute(
                select(dataset_versions_table.c.manifest).where(
                    dataset_versions_table.c.data_version == version_id
                )
            ).scalar_one_or_none()
        return DatasetManifest.model_validate(payload) if payload is not None else None

    def list_versions(self, *, include_quarantined: bool = False) -> list[DatasetManifest]:
        with self.engine.connect() as connection:
            query = select(dataset_versions_table.c.manifest)
            if not include_quarantined:
                query = query.where(dataset_versions_table.c.status == "published")
            payloads = connection.execute(
                query.order_by(desc(dataset_versions_table.c.created_at_utc))
            ).scalars()
            return [DatasetManifest.model_validate(payload) for payload in payloads]

    def record_task(self, dataset: str, provider: str, fingerprint: str, status: str) -> str:
        idempotency_key = f"{provider}:{dataset}:{fingerprint}"
        with self._connection() as connection:
            existing = connection.execute(
                select(data_tasks_table.c.task_id).where(
                    data_tasks_table.c.idempotency_key == idempotency_key
                )
            ).scalar_one_or_none()
            if existing is not None:
                return str(existing)
            task_id = str(uuid7())
            now = datetime.now(UTC)
            connection.execute(
                insert(data_tasks_table).values(
                    task_id=task_id,
                    idempotency_key=idempotency_key,
                    request_key=fingerprint,
                    request_payload={
                        "provider_id": provider,
                        "dataset": dataset,
                        "legacy_fingerprint": fingerprint,
                    },
                    dataset=dataset,
                    provider=provider,
                    status=status,
                    created_at_utc=now,
                    updated_at_utc=now,
                )
            )
            return task_id

    def begin_task(self, request: DataTaskRequest) -> str:
        with self._connection() as connection:
            existing = connection.execute(
                select(data_tasks_table.c.task_id).where(
                    data_tasks_table.c.request_key == request.request_key
                )
            ).scalar_one_or_none()
            if existing is not None:
                return str(existing)
            task_id = str(uuid7())
            now = datetime.now(UTC)
            connection.execute(
                insert(data_tasks_table).values(
                    task_id=task_id,
                    idempotency_key=request.request_key,
                    request_key=request.request_key,
                    request_payload=request.canonical_payload(),
                    dataset=request.dataset.value,
                    provider=request.provider_id,
                    status="queued",
                    created_at_utc=now,
                    updated_at_utc=now,
                )
            )
            return task_id

    def completed_version(self, request_key: str) -> DatasetManifest | None:
        with self.engine.connect() as connection:
            version_id = connection.execute(
                select(data_tasks_table.c.data_version).where(
                    data_tasks_table.c.request_key == request_key,
                    data_tasks_table.c.status == "completed",
                )
            ).scalar_one_or_none()
        return self.get(str(version_id)) if version_id is not None else None

    def update_task_status(self, task_id: str, status: str) -> None:
        with self._connection() as connection:
            connection.execute(
                data_tasks_table.update()
                .where(data_tasks_table.c.task_id == task_id)
                .values(status=status, updated_at_utc=datetime.now(UTC))
            )

    def begin_segment(self, task_id: str, segment_key: str) -> tuple[str, dict[str, object] | None]:
        with self._connection() as connection:
            row = (
                connection.execute(
                    select(
                        data_task_segments_table.c.segment_id,
                        data_task_segments_table.c.status,
                        data_task_segments_table.c.checkpoint,
                    ).where(
                        data_task_segments_table.c.task_id == task_id,
                        data_task_segments_table.c.segment_key == segment_key,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is not None:
                if row["status"] == "completed":
                    return str(row["segment_id"]), dict(row["checkpoint"])
                segment_id = str(row["segment_id"])
                connection.execute(
                    data_task_segments_table.update()
                    .where(data_task_segments_table.c.segment_id == segment_id)
                    .values(status="collecting", updated_at_utc=datetime.now(UTC))
                )
                return segment_id, None
            segment_id = str(uuid7())
            connection.execute(
                insert(data_task_segments_table).values(
                    segment_id=segment_id,
                    task_id=task_id,
                    segment_key=segment_key,
                    status="collecting",
                    checkpoint={},
                    updated_at_utc=datetime.now(UTC),
                )
            )
            return segment_id, None

    def finish_segment(
        self,
        segment_id: str,
        status: str,
        checkpoint: dict[str, object],
        content_sha256: str | None,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                data_task_segments_table.update()
                .where(data_task_segments_table.c.segment_id == segment_id)
                .values(
                    status=status,
                    checkpoint=checkpoint,
                    content_sha256=content_sha256,
                    updated_at_utc=datetime.now(UTC),
                )
            )

    def finish_task(
        self,
        task_id: str,
        status: str,
        content_fingerprint: str | None,
        version_id: str | None,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                data_tasks_table.update()
                .where(data_tasks_table.c.task_id == task_id)
                .values(
                    status=status,
                    content_fingerprint=content_fingerprint,
                    data_version=version_id,
                    updated_at_utc=datetime.now(UTC),
                )
            )

    def save_snapshot(self, snapshot: DataSnapshotManifest) -> None:
        payload = json.loads(snapshot.model_dump_json())
        with self._connection() as connection:
            connection.execute(
                insert(data_snapshots_table).values(
                    data_snapshot_id=snapshot.data_snapshot_id,
                    status=snapshot.status,
                    start_date=snapshot.start_date,
                    end_date=snapshot.end_date,
                    created_at_utc=snapshot.created_at_utc,
                    manifest=payload,
                    quality_status=snapshot.quality_status,
                    reconciliation_status=snapshot.reconciliation_status,
                    critical_conflict_count=snapshot.critical_conflict_count,
                    warning_count=snapshot.warning_count,
                    quality_report_hash=snapshot.quality_report_hash,
                )
            )
            connection.execute(
                insert(data_snapshot_members_table),
                [
                    {
                        "data_snapshot_id": snapshot.data_snapshot_id,
                        "dataset": member.dataset.value,
                        "data_version": member.data_version,
                    }
                    for member in snapshot.members
                ],
            )

    def get_snapshot(self, snapshot_id: str) -> DataSnapshotManifest | None:
        with self.engine.connect() as connection:
            payload = connection.execute(
                select(data_snapshots_table.c.manifest).where(
                    data_snapshots_table.c.data_snapshot_id == snapshot_id
                )
            ).scalar_one_or_none()
        return DataSnapshotManifest.model_validate(payload) if payload is not None else None

    def record_archive_attempt(
        self, version_id: str, target: str, status: str, details: dict[str, object]
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                insert(dataset_archive_attempts_table).values(
                    archive_attempt_id=str(uuid7()),
                    data_version=version_id,
                    target=target,
                    status=status,
                    details=details,
                    created_at_utc=datetime.now(UTC),
                )
            )

    def observe_source_schema(
        self, provider: str, dataset: str, endpoint: str, fingerprint: str
    ) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                select(
                    source_schema_observations_table.c.observation_id,
                    source_schema_observations_table.c.fingerprint,
                ).where(
                    source_schema_observations_table.c.provider == provider,
                    source_schema_observations_table.c.dataset == dataset,
                    source_schema_observations_table.c.endpoint == endpoint,
                )
            ).one_or_none()
            now = datetime.now(UTC)
            if row is None:
                connection.execute(
                    insert(source_schema_observations_table).values(
                        observation_id=str(uuid7()),
                        provider=provider,
                        dataset=dataset,
                        endpoint=endpoint,
                        fingerprint=fingerprint,
                        first_seen_at_utc=now,
                        last_seen_at_utc=now,
                    )
                )
                return False
            changed = str(row.fingerprint) != fingerprint
            connection.execute(
                source_schema_observations_table.update()
                .where(source_schema_observations_table.c.observation_id == row.observation_id)
                .values(last_seen_at_utc=now)
            )
            return changed

    def save_reconciliation(self, report: DataReconciliationRun) -> None:
        with self._connection() as connection:
            connection.execute(
                insert(data_reconciliation_runs_table).values(
                    reconciliation_id=report.reconciliation_id,
                    dataset=report.dataset.value,
                    start_date=report.start_date,
                    end_date=report.end_date,
                    primary_version_id=report.primary_version_id,
                    secondary_version_id=report.secondary_version_id,
                    primary_manifest_sha256=report.primary_manifest_sha256,
                    secondary_manifest_sha256=report.secondary_manifest_sha256,
                    rules_version=report.rules_version,
                    compared_row_count=report.compared_row_count,
                    critical_conflict_count=report.critical_conflict_count,
                    warning_count=report.warning_count,
                    result_sha256=report.result_sha256,
                    status=report.status,
                    created_at_utc=report.created_at_utc,
                )
            )
            connection.execute(
                insert(data_reconciliation_findings_table),
                [item.model_dump(mode="json") for item in report.findings],
            )

    def list_reconciliations(
        self, dataset: DatasetName | None = None
    ) -> list[DataReconciliationRun]:
        statement = select(data_reconciliation_runs_table).order_by(
            desc(data_reconciliation_runs_table.c.created_at_utc)
        )
        if dataset is not None:
            statement = statement.where(data_reconciliation_runs_table.c.dataset == dataset.value)
        with self.engine.connect() as connection:
            rows = [dict(row) for row in connection.execute(statement).mappings()]
            return [self._reconciliation_from_rows(connection, row) for row in rows]

    def get_reconciliation(self, reconciliation_id: str) -> DataReconciliationRun | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(data_reconciliation_runs_table).where(
                        data_reconciliation_runs_table.c.reconciliation_id == reconciliation_id
                    )
                )
                .mappings()
                .one_or_none()
            )
            return self._reconciliation_from_rows(connection, dict(row)) if row else None

    @staticmethod
    def _reconciliation_from_rows(
        connection: Connection, row: dict[str, object]
    ) -> DataReconciliationRun:
        dataset = DatasetName(str(row.pop("dataset")))
        findings = connection.execute(
            select(data_reconciliation_findings_table).where(
                data_reconciliation_findings_table.c.reconciliation_id == row["reconciliation_id"]
            )
        ).mappings()
        return DataReconciliationRun.model_validate(
            {
                **row,
                "dataset": dataset,
                "findings": [dict(item) for item in findings],
            }
        )
