"""Add immutable multi-source reconciliation reports and snapshot quality columns."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260812_0011"
down_revision: str | None = "20260812_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "data_snapshots",
        sa.Column("quality_status", sa.String(16), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "data_snapshots",
        sa.Column("reconciliation_status", sa.String(16), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "data_snapshots",
        sa.Column("critical_conflict_count", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "data_snapshots",
        sa.Column("warning_count", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column("data_snapshots", sa.Column("quality_report_hash", sa.String(64)))
    op.create_table(
        "data_reconciliation_runs",
        sa.Column("reconciliation_id", sa.String(36), primary_key=True),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column(
            "primary_version_id",
            sa.String(36),
            sa.ForeignKey("dataset_versions.data_version"),
            nullable=False,
        ),
        sa.Column(
            "secondary_version_id",
            sa.String(36),
            sa.ForeignKey("dataset_versions.data_version"),
            nullable=False,
        ),
        sa.Column("primary_manifest_sha256", sa.String(64), nullable=False),
        sa.Column("secondary_manifest_sha256", sa.String(64), nullable=False),
        sa.Column("rules_version", sa.String(32), nullable=False),
        sa.Column("compared_row_count", sa.BigInteger(), nullable=False),
        sa.Column("critical_conflict_count", sa.BigInteger(), nullable=False),
        sa.Column("warning_count", sa.BigInteger(), nullable=False),
        sa.Column("result_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('passed','blocked','warning')", name="ck_data_recon_status"),
    )
    op.create_table(
        "data_reconciliation_findings",
        sa.Column("finding_id", sa.String(36), primary_key=True),
        sa.Column(
            "reconciliation_id",
            sa.String(36),
            sa.ForeignKey("data_reconciliation_runs.reconciliation_id"),
            nullable=False,
        ),
        sa.Column("row_key", sa.String(256), nullable=False),
        sa.Column("field", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("primary_value", sa.Text()),
        sa.Column("secondary_value", sa.Text()),
        sa.Column("message", sa.Text(), nullable=False),
    )
    op.create_index(
        "ix_data_recon_findings_run", "data_reconciliation_findings", ["reconciliation_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_data_recon_findings_run", table_name="data_reconciliation_findings")
    op.drop_table("data_reconciliation_findings")
    op.drop_table("data_reconciliation_runs")
    op.drop_column("data_snapshots", "quality_report_hash")
    op.drop_column("data_snapshots", "warning_count")
    op.drop_column("data_snapshots", "critical_conflict_count")
    op.drop_column("data_snapshots", "reconciliation_status")
    op.drop_column("data_snapshots", "quality_status")
