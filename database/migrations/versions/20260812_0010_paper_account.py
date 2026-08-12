"""Add the append-only Paper account facts and fixed portfolio provenance."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260812_0010"
down_revision: str | None = "20260812_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("portfolio_members", sa.Column("source_experiment_id", sa.String(36)))
    op.add_column("portfolio_members", sa.Column("data_snapshot_id", sa.String(36)))
    op.add_column("portfolio_members", sa.Column("target_artifact_sha256", sa.String(64)))
    op.add_column("portfolio_runs", sa.Column("paper_account_id", sa.String(36)))

    op.create_table(
        "paper_accounts",
        sa.Column("account_id", sa.String(36), primary_key=True),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("app_users.user_id"), nullable=False),
        sa.Column("portfolio_id", sa.String(36), sa.ForeignKey("portfolios.portfolio_id")),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("initial_cash", sa.Numeric(30, 4), nullable=False),
        sa.Column("cash", sa.Numeric(30, 4), nullable=False),
        sa.Column("available_cash", sa.Numeric(30, 4), nullable=False),
        sa.Column("current_trade_date", sa.Date()),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_id", name="uq_paper_account_owner"),
        sa.CheckConstraint(
            "status IN ('active','blocked','closed')", name="ck_paper_account_status"
        ),
        sa.CheckConstraint("initial_cash = 200000.0000", name="ck_paper_account_initial_cash"),
    )
    op.create_index(
        "uq_paper_account_active_portfolio",
        "paper_accounts",
        ["portfolio_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND portfolio_id IS NOT NULL"),
    )
    op.create_table(
        "paper_account_snapshots",
        sa.Column(
            "account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("cash", sa.Numeric(30, 4), nullable=False),
        sa.Column("market_value", sa.Numeric(30, 4), nullable=False),
        sa.Column("total_equity", sa.Numeric(30, 4), nullable=False),
        sa.Column("available_cash", sa.Numeric(30, 4), nullable=False),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("output_sha256", sa.String(64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("account_id", "trade_date"),
    )
    op.create_table(
        "paper_positions",
        sa.Column(
            "account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("instrument_id", sa.String(128), nullable=False),
        sa.Column("total_quantity", sa.BigInteger(), nullable=False),
        sa.Column("sellable_quantity", sa.BigInteger(), nullable=False),
        sa.Column("acquired_today", sa.BigInteger(), nullable=False),
        sa.Column("market_price", sa.Numeric(30, 4)),
        sa.Column("market_value", sa.Numeric(30, 4)),
        sa.PrimaryKeyConstraint("account_id", "trade_date", "instrument_id"),
    )
    op.create_table(
        "paper_orders",
        sa.Column("order_id", sa.String(64), primary_key=True),
        sa.Column(
            "account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False
        ),
        sa.Column(
            "portfolio_run_id",
            sa.String(36),
            sa.ForeignKey("portfolio_runs.portfolio_run_id"),
            nullable=False,
        ),
        sa.Column("instrument_id", sa.String(128), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("filled_quantity", sa.BigInteger(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("terminal_code", sa.String(64)),
        sa.CheckConstraint("side IN ('buy','sell')", name="ck_paper_order_side"),
    )
    op.create_table(
        "paper_fills",
        sa.Column("fill_id", sa.String(64), primary_key=True),
        sa.Column(
            "order_id", sa.String(64), sa.ForeignKey("paper_orders.order_id"), nullable=False
        ),
        sa.Column(
            "account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False
        ),
        sa.Column(
            "portfolio_run_id",
            sa.String(36),
            sa.ForeignKey("portfolio_runs.portfolio_run_id"),
            nullable=False,
        ),
        sa.Column("instrument_id", sa.String(128), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("price", sa.Numeric(30, 4), nullable=False),
        sa.Column("notional", sa.Numeric(30, 4), nullable=False),
        sa.Column("commission", sa.Numeric(30, 4), nullable=False),
        sa.Column("stamp_tax", sa.Numeric(30, 4), nullable=False),
        sa.Column("transfer_fee", sa.Numeric(30, 4), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
    )
    op.create_table(
        "paper_ledger_entries",
        sa.Column("entry_id", sa.String(64), primary_key=True),
        sa.Column(
            "account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False
        ),
        sa.Column(
            "portfolio_run_id", sa.String(36), sa.ForeignKey("portfolio_runs.portfolio_run_id")
        ),
        sa.Column("trade_date", sa.Date()),
        sa.Column("instrument_id", sa.String(128), nullable=False, server_default=""),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("cash_delta", sa.Numeric(30, 4), nullable=False),
        sa.Column("quantity_delta", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "paper_reconciliations",
        sa.Column("reconciliation_id", sa.String(36), primary_key=True),
        sa.Column(
            "account_id", sa.String(36), sa.ForeignKey("paper_accounts.account_id"), nullable=False
        ),
        sa.Column(
            "portfolio_run_id", sa.String(36), sa.ForeignKey("portfolio_runs.portfolio_run_id")
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("expected_cash", sa.Numeric(30, 4), nullable=False),
        sa.Column("actual_cash", sa.Numeric(30, 4), nullable=False),
        sa.Column("cash_difference", sa.Numeric(30, 4), nullable=False),
        sa.Column("position_difference_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("details", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("result_sha256", sa.String(64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('passed','blocked')", name="ck_paper_reconciliation_status"),
    )
    op.create_table(
        "paper_run_schedules",
        sa.Column(
            "account_id",
            sa.String(36),
            sa.ForeignKey("paper_accounts.account_id"),
            primary_key=True,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("run_time", sa.String(5), nullable=False, server_default="16:30"),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="Asia/Shanghai"),
        sa.Column("last_scheduled_trade_date", sa.Date()),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("paper_run_schedules")
    op.drop_table("paper_reconciliations")
    op.drop_table("paper_ledger_entries")
    op.drop_table("paper_fills")
    op.drop_table("paper_orders")
    op.drop_table("paper_positions")
    op.drop_table("paper_account_snapshots")
    op.drop_index("uq_paper_account_active_portfolio", table_name="paper_accounts")
    op.drop_table("paper_accounts")
    op.drop_column("portfolio_runs", "paper_account_id")
    op.drop_column("portfolio_members", "target_artifact_sha256")
    op.drop_column("portfolio_members", "data_snapshot_id")
    op.drop_column("portfolio_members", "source_experiment_id")
