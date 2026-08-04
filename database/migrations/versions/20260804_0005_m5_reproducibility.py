"""Add M5 experiment reproducibility, replay and archive records."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260804_0005"
down_revision: str | None = "20260803_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "experiments",
        sa.Column("producer_git_sha", sa.String(40), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "experiments",
        sa.Column("producer_code_hash", sa.String(64), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "experiments",
        sa.Column(
            "environment_lock_sha256", sa.String(64), nullable=False, server_default="unknown"
        ),
    )
    op.add_column(
        "experiments",
        sa.Column("engine_version", sa.String(32), nullable=False, server_default="unknown"),
    )
    op.create_index("ix_experiments_data_snapshot", "experiments", ["data_snapshot_id"])
    op.create_index("ix_experiments_strategy_version", "experiments", ["strategy_version_id"])
    op.create_index("ix_experiments_created", "experiments", ["created_at_utc"])
    op.create_table(
        "experiment_replays",
        sa.Column("replay_id", sa.String(36), primary_key=True),
        sa.Column(
            "experiment_id",
            sa.String(36),
            sa.ForeignKey("experiments.experiment_id"),
            nullable=False,
        ),
        sa.Column(
            "task_id", sa.String(36), sa.ForeignKey("tasks.task_id"), nullable=False, unique=True
        ),
        sa.Column("engine_version", sa.String(32), nullable=False),
        sa.Column("producer_git_sha", sa.String(40), nullable=False),
        sa.Column("producer_code_hash", sa.String(64), nullable=False),
        sa.Column("expected_hash", sa.String(64), nullable=False),
        sa.Column("replay_hash", sa.String(64), nullable=False),
        sa.Column("hash_matched", sa.Boolean(), nullable=False),
        sa.Column("ran_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index("ix_experiment_replays_experiment", "experiment_replays", ["experiment_id"])
    op.create_table(
        "experiment_archive_attempts",
        sa.Column("archive_attempt_id", sa.String(36), primary_key=True),
        sa.Column(
            "experiment_id",
            sa.String(36),
            sa.ForeignKey("experiments.experiment_id"),
            nullable=False,
        ),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_experiment_archive_experiment", "experiment_archive_attempts", ["experiment_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_experiment_archive_experiment", table_name="experiment_archive_attempts")
    op.drop_table("experiment_archive_attempts")
    op.drop_index("ix_experiment_replays_experiment", table_name="experiment_replays")
    op.drop_table("experiment_replays")
    op.drop_index("ix_experiments_created", table_name="experiments")
    op.drop_index("ix_experiments_strategy_version", table_name="experiments")
    op.drop_index("ix_experiments_data_snapshot", table_name="experiments")
    op.drop_column("experiments", "engine_version")
    op.drop_column("experiments", "environment_lock_sha256")
    op.drop_column("experiments", "producer_code_hash")
    op.drop_column("experiments", "producer_git_sha")
