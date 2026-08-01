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

from quant.data.models import DatasetManifest, InstrumentRef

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
    Column("schema_version", String(64), nullable=False),
    Column("supersedes_version_id", String(36), nullable=True),
    Column("archive_status", String(32), nullable=False),
    Column("row_count", BigInteger, nullable=False),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
    Column("published_at_utc", DateTime(timezone=True), nullable=True),
    Column("manifest", JSON, nullable=False),
    UniqueConstraint("dataset", "content_fingerprint", name="uq_dataset_content"),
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
    UniqueConstraint("data_version", "relative_path", name="uq_dataset_file_path"),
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
    Column("dataset", String(64), nullable=False),
    Column("provider", String(64), nullable=False),
    Column("status", String(32), nullable=False),
    Column("error_summary", Text, nullable=True),
    Column("created_at_utc", DateTime(timezone=True), nullable=False),
    Column("updated_at_utc", DateTime(timezone=True), nullable=False),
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

    def find_by_fingerprint(self, dataset: str, fingerprint: str) -> DatasetManifest | None: ...

    def latest(self, dataset: str) -> DatasetManifest | None: ...

    def save(self, manifest: DatasetManifest) -> None: ...

    def get(self, version_id: str) -> DatasetManifest | None: ...

    def list_versions(self) -> list[DatasetManifest]: ...

    def record_task(
        self, dataset: str, provider: str, fingerprint: str, status: str
    ) -> str: ...


class InMemoryMetadataRepository:
    def __init__(self) -> None:
        self._instruments: dict[tuple[str, str, str], str] = {}
        self._manifests: dict[str, DatasetManifest] = {}
        self._tasks: dict[str, str] = {}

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

    def latest(self, dataset: str) -> DatasetManifest | None:
        matches = [item for item in self._manifests.values() if item.dataset.value == dataset]
        return max(matches, key=lambda item: item.created_at_utc, default=None)

    def save(self, manifest: DatasetManifest) -> None:
        if manifest.data_version in self._manifests:
            raise ValueError("Published versions are immutable.")
        self._manifests[manifest.data_version] = manifest

    def get(self, version_id: str) -> DatasetManifest | None:
        return self._manifests.get(version_id)

    def list_versions(self) -> list[DatasetManifest]:
        return sorted(self._manifests.values(), key=lambda item: item.created_at_utc, reverse=True)

    def record_task(
        self, dataset: str, provider: str, fingerprint: str, status: str
    ) -> str:
        del dataset, provider, status
        return self._tasks.setdefault(fingerprint, str(uuid7()))


class SqlAlchemyMetadataRepository:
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
                            instrument_identifiers_table.c.exchange
                            == reference.exchange.value,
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

    def find_by_fingerprint(self, dataset: str, fingerprint: str) -> DatasetManifest | None:
        with self.engine.connect() as connection:
            payload = connection.execute(
                select(dataset_versions_table.c.manifest).where(
                    dataset_versions_table.c.dataset == dataset,
                    dataset_versions_table.c.content_fingerprint == fingerprint,
                )
            ).scalar_one_or_none()
        return DatasetManifest.model_validate(payload) if payload is not None else None

    def latest(self, dataset: str) -> DatasetManifest | None:
        with self.engine.connect() as connection:
            payload = connection.execute(
                select(dataset_versions_table.c.manifest)
                .where(dataset_versions_table.c.dataset == dataset)
                .order_by(desc(dataset_versions_table.c.created_at_utc))
                .limit(1)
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
                        item.severity.value == "fatal"
                        for item in manifest.quality_report.findings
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

    def list_versions(self) -> list[DatasetManifest]:
        with self.engine.connect() as connection:
            payloads = connection.execute(
                select(dataset_versions_table.c.manifest).order_by(
                    desc(dataset_versions_table.c.created_at_utc)
                )
            ).scalars()
            return [DatasetManifest.model_validate(payload) for payload in payloads]

    def record_task(
        self, dataset: str, provider: str, fingerprint: str, status: str
    ) -> str:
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
                    dataset=dataset,
                    provider=provider,
                    status=status,
                    created_at_utc=now,
                    updated_at_utc=now,
                )
            )
            return task_id
