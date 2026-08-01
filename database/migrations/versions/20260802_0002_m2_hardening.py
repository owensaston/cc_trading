"""Harden M2 publication semantics and add immutable data snapshots."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260802_0002"
down_revision: str | None = "20260801_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE dataset_versions DISABLE TRIGGER dataset_versions_immutable")
    op.add_column("dataset_versions", sa.Column("publication_fingerprint", sa.String(64)))
    op.add_column("dataset_versions", sa.Column("request_key", sa.String(64)))
    op.add_column("dataset_versions", sa.Column("series_key", sa.String(64)))
    op.execute(
        """
        UPDATE dataset_versions
        SET publication_fingerprint = content_fingerprint,
            request_key = content_fingerprint,
            series_key = dataset
        """
    )
    op.alter_column("dataset_versions", "publication_fingerprint", nullable=False)
    op.alter_column("dataset_versions", "request_key", nullable=False)
    op.alter_column("dataset_versions", "series_key", nullable=False)
    op.drop_constraint("uq_dataset_content", "dataset_versions", type_="unique")
    op.create_unique_constraint(
        "uq_dataset_publication",
        "dataset_versions",
        ["dataset", "publication_fingerprint"],
    )
    op.create_foreign_key(
        "fk_dataset_versions_supersedes",
        "dataset_versions",
        "dataset_versions",
        ["supersedes_version_id"],
        ["data_version"],
    )
    op.execute("ALTER TABLE dataset_versions ENABLE TRIGGER dataset_versions_immutable")

    op.drop_constraint("uq_dataset_file_path", "dataset_files", type_="unique")
    op.create_unique_constraint(
        "uq_dataset_file_relative_path", "dataset_files", ["relative_path"]
    )

    op.add_column("data_tasks", sa.Column("request_key", sa.String(64)))
    op.add_column("data_tasks", sa.Column("request_payload", sa.JSON()))
    op.add_column("data_tasks", sa.Column("content_fingerprint", sa.String(64)))
    op.add_column("data_tasks", sa.Column("data_version", sa.String(36)))
    op.execute(
        """
        UPDATE data_tasks
        SET request_key = md5(idempotency_key),
            request_payload = json_build_object(
                'provider_id', provider,
                'dataset', dataset,
                'legacy_idempotency_key', idempotency_key
            )
        """
    )
    op.alter_column("data_tasks", "request_key", nullable=False)
    op.alter_column("data_tasks", "request_payload", nullable=False)
    op.create_index("ix_data_tasks_request_key", "data_tasks", ["request_key"], unique=True)
    op.create_foreign_key(
        "fk_data_tasks_version",
        "data_tasks",
        "dataset_versions",
        ["data_version"],
        ["data_version"],
    )

    op.create_table(
        "data_task_segments",
        sa.Column("segment_id", sa.String(36), primary_key=True),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("data_tasks.task_id"), nullable=False),
        sa.Column("segment_key", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("checkpoint", sa.JSON(), nullable=False),
        sa.Column("content_sha256", sa.String(64)),
        sa.Column("error_summary", sa.Text()),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("task_id", "segment_key", name="uq_data_task_segment"),
    )
    op.create_table(
        "source_schema_observations",
        sa.Column("observation_id", sa.String(36), primary_key=True),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column("endpoint", sa.String(128), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("first_seen_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "provider", "dataset", "endpoint", name="uq_source_schema_endpoint"
        ),
    )
    op.create_table(
        "data_snapshots",
        sa.Column("data_snapshot_id", sa.String(36), primary_key=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
    )
    op.create_table(
        "data_snapshot_members",
        sa.Column(
            "data_snapshot_id",
            sa.String(36),
            sa.ForeignKey("data_snapshots.data_snapshot_id"),
            nullable=False,
        ),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column(
            "data_version",
            sa.String(36),
            sa.ForeignKey("dataset_versions.data_version"),
            nullable=False,
        ),
        sa.UniqueConstraint("data_snapshot_id", "dataset", name="uq_data_snapshot_dataset"),
    )
    op.create_table(
        "dataset_archive_attempts",
        sa.Column("archive_attempt_id", sa.String(36), primary_key=True),
        sa.Column(
            "data_version",
            sa.String(36),
            sa.ForeignKey("dataset_versions.data_version"),
            nullable=False,
        ),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("dataset_archive_attempts")
    op.drop_table("data_snapshot_members")
    op.drop_table("data_snapshots")
    op.drop_table("source_schema_observations")
    op.drop_table("data_task_segments")
    op.drop_constraint("fk_data_tasks_version", "data_tasks", type_="foreignkey")
    op.drop_index("ix_data_tasks_request_key", table_name="data_tasks")
    op.drop_column("data_tasks", "data_version")
    op.drop_column("data_tasks", "content_fingerprint")
    op.drop_column("data_tasks", "request_payload")
    op.drop_column("data_tasks", "request_key")
    op.drop_constraint("uq_dataset_file_relative_path", "dataset_files", type_="unique")
    op.create_unique_constraint(
        "uq_dataset_file_path", "dataset_files", ["data_version", "relative_path"]
    )
    op.execute("ALTER TABLE dataset_versions DISABLE TRIGGER dataset_versions_immutable")
    op.drop_constraint("fk_dataset_versions_supersedes", "dataset_versions", type_="foreignkey")
    op.drop_constraint("uq_dataset_publication", "dataset_versions", type_="unique")
    op.create_unique_constraint(
        "uq_dataset_content", "dataset_versions", ["dataset", "content_fingerprint"]
    )
    op.drop_column("dataset_versions", "series_key")
    op.drop_column("dataset_versions", "request_key")
    op.drop_column("dataset_versions", "publication_fingerprint")
    op.execute("ALTER TABLE dataset_versions ENABLE TRIGGER dataset_versions_immutable")
