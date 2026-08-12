"""Persist deterministic Shadow/Paper portfolio runs and risk decisions."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260812_0009"
down_revision: str | None = "20260812_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "portfolio_runs",
        sa.Column("portfolio_run_id", sa.String(36), primary_key=True),
        sa.Column(
            "portfolio_id", sa.String(36), sa.ForeignKey("portfolios.portfolio_id"), nullable=False
        ),
        sa.Column(
            "portfolio_version_id",
            sa.String(36),
            sa.ForeignKey("portfolio_versions.portfolio_version_id"),
            nullable=False,
        ),
        sa.Column(
            "task_id", sa.String(36), sa.ForeignKey("tasks.task_id"), nullable=False, unique=True
        ),
        sa.Column("data_snapshot_id", sa.String(36), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("random_seed", sa.Integer(), nullable=False, server_default="42"),
        sa.Column("status", sa.String(32), nullable=False, server_default="queued"),
        sa.Column("risk_decision", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("block_reason", sa.Text()),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("output_sha256", sa.String(64)),
        sa.Column("account_reconciled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("paper_account", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("mode IN ('shadow','paper')", name="ck_portfolio_run_mode"),
        sa.CheckConstraint(
            "status IN ('queued','running','completed','blocked','failed')",
            name="ck_portfolio_run_status",
        ),
        sa.CheckConstraint(
            "risk_decision IN ('pending','accepted','blocked')",
            name="ck_portfolio_run_risk_decision",
        ),
        sa.CheckConstraint("start_date <= end_date", name="ck_portfolio_run_dates"),
    )
    op.create_index(
        "ix_portfolio_runs_portfolio_created",
        "portfolio_runs",
        ["portfolio_id", "created_at_utc"],
    )
    op.create_table(
        "portfolio_allocations",
        sa.Column(
            "portfolio_run_id",
            sa.String(36),
            sa.ForeignKey("portfolio_runs.portfolio_run_id"),
            nullable=False,
        ),
        sa.Column(
            "strategy_version_id",
            sa.String(36),
            sa.ForeignKey("strategy_versions.strategy_version_id"),
            nullable=False,
        ),
        sa.Column("lifecycle_status", sa.String(32), nullable=False),
        sa.Column("configured_weight", sa.Numeric(30, 10), nullable=False),
        sa.Column("accepted_weight", sa.Numeric(30, 10), nullable=False),
        sa.Column("sleeve_cash_weight", sa.Numeric(30, 10), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.PrimaryKeyConstraint("portfolio_run_id", "strategy_version_id"),
    )
    op.create_table(
        "portfolio_risk_events",
        sa.Column("risk_event_id", sa.String(36), primary_key=True),
        sa.Column(
            "portfolio_run_id",
            sa.String(36),
            sa.ForeignKey("portfolio_runs.portfolio_run_id"),
            nullable=False,
        ),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("details", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_portfolio_risk_events_run_created",
        "portfolio_risk_events",
        ["portfolio_run_id", "created_at_utc"],
    )


def downgrade() -> None:
    op.drop_index("ix_portfolio_risk_events_run_created", table_name="portfolio_risk_events")
    op.drop_table("portfolio_risk_events")
    op.drop_table("portfolio_allocations")
    op.drop_index("ix_portfolio_runs_portfolio_created", table_name="portfolio_runs")
    op.drop_table("portfolio_runs")
