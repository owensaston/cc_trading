"""Create milestone-2 data metadata tables."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260801_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "instruments",
        sa.Column("instrument_id", sa.String(36), primary_key=True),
        sa.Column("asset_type", sa.String(32), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("listed_date", sa.Date(), nullable=True),
        sa.Column("delisted_date", sa.Date(), nullable=True),
        sa.Column("is_st", sa.Boolean(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "instrument_identifiers",
        sa.Column("identifier_id", sa.String(36), primary_key=True),
        sa.Column(
            "instrument_id",
            sa.String(36),
            sa.ForeignKey("instruments.instrument_id"),
            nullable=False,
        ),
        sa.Column("exchange", sa.String(16), nullable=False),
        sa.Column("local_code", sa.String(32), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.UniqueConstraint(
            "exchange", "local_code", "valid_from", name="uq_instrument_identifier"
        ),
    )
    op.create_table(
        "data_tasks",
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "uq_current_instrument_identifier",
        "instrument_identifiers",
        ["exchange", "local_code"],
        unique=True,
        postgresql_where=sa.text("valid_to IS NULL"),
    )
    op.create_table(
        "dataset_versions",
        sa.Column("data_version", sa.String(36), primary_key=True),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("content_fingerprint", sa.String(64), nullable=False),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("supersedes_version_id", sa.String(36), nullable=True),
        sa.Column("archive_status", sa.String(32), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.UniqueConstraint("dataset", "content_fingerprint", name="uq_dataset_content"),
    )
    op.create_index("ix_dataset_versions_dataset", "dataset_versions", ["dataset"])
    op.create_table(
        "dataset_files",
        sa.Column("file_id", sa.String(36), primary_key=True),
        sa.Column(
            "data_version",
            sa.String(36),
            sa.ForeignKey("dataset_versions.data_version"),
            nullable=False,
        ),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("data_version", "relative_path", name="uq_dataset_file_path"),
    )
    op.create_table(
        "data_quality_reports",
        sa.Column("quality_report_id", sa.String(36), primary_key=True),
        sa.Column(
            "data_version",
            sa.String(36),
            sa.ForeignKey("dataset_versions.data_version"),
            nullable=False,
        ),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("fatal", sa.Boolean(), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
    )
    op.execute(
        """
        CREATE FUNCTION reject_published_dataset_version_mutation()
        RETURNS trigger AS $$
        BEGIN
            IF OLD.status = 'published' THEN
                RAISE EXCEPTION 'published dataset versions are immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER dataset_versions_immutable
        BEFORE UPDATE OR DELETE ON dataset_versions
        FOR EACH ROW EXECUTE FUNCTION reject_published_dataset_version_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS dataset_versions_immutable ON dataset_versions")
    op.execute("DROP FUNCTION IF EXISTS reject_published_dataset_version_mutation")
    op.drop_table("data_quality_reports")
    op.drop_table("dataset_files")
    op.drop_index("ix_dataset_versions_dataset", table_name="dataset_versions")
    op.drop_table("dataset_versions")
    op.drop_table("data_tasks")
    op.drop_index("uq_current_instrument_identifier", table_name="instrument_identifiers")
    op.drop_table("instrument_identifiers")
    op.drop_table("instruments")
