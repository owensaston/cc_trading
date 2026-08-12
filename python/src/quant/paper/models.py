"""Immutable Paper account facts; monetary values remain decimal strings at API boundaries."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer


class PaperAccount(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    owner_id: str
    status: Literal["active", "blocked", "closed"] = "active"
    portfolio_id: str | None = None
    initial_cash: Decimal = Decimal("200000.0000")
    cash: Decimal = Decimal("200000.0000")
    available_cash: Decimal = Decimal("200000.0000")
    current_trade_date: date | None = None
    created_at_utc: datetime
    updated_at_utc: datetime

    @field_serializer("initial_cash", "cash", "available_cash")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.4f}"


class PaperAccountSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    trade_date: date
    cash: Decimal
    market_value: Decimal
    total_equity: Decimal
    available_cash: Decimal
    input_sha256: str
    output_sha256: str
    created_at_utc: datetime

    @field_serializer("cash", "market_value", "total_equity", "available_cash")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.4f}"


class PaperPosition(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    trade_date: date
    instrument_id: str
    total_quantity: int = Field(ge=0)
    sellable_quantity: int = Field(ge=0)
    acquired_today: int = Field(ge=0)
    market_price: Decimal | None = None
    market_value: Decimal | None = None

    @field_serializer("market_price", "market_value")
    def serialize_optional_money(self, value: Decimal | None) -> str | None:
        return f"{value:.4f}" if value is not None else None


class PaperOrder(BaseModel):
    model_config = ConfigDict(frozen=True)

    order_id: str
    account_id: str
    portfolio_run_id: str
    instrument_id: str
    side: Literal["buy", "sell"]
    quantity: int = Field(ge=0)
    filled_quantity: int = Field(ge=0)
    trade_date: date
    status: str
    terminal_code: str | None = None


class PaperFill(BaseModel):
    model_config = ConfigDict(frozen=True)

    fill_id: str
    order_id: str
    account_id: str
    portfolio_run_id: str
    instrument_id: str
    side: Literal["buy", "sell"]
    quantity: int = Field(gt=0)
    price: Decimal
    notional: Decimal
    commission: Decimal
    stamp_tax: Decimal
    transfer_fee: Decimal
    trade_date: date

    @field_serializer("price")
    def serialize_price(self, value: Decimal) -> str:
        return f"{value:.4f}"

    @field_serializer("notional", "commission", "stamp_tax", "transfer_fee")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.4f}"


class PaperLedgerEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    entry_id: str
    account_id: str
    portfolio_run_id: str | None = None
    trade_date: date | None = None
    instrument_id: str = ""
    code: str
    cash_delta: Decimal
    quantity_delta: int

    @field_serializer("cash_delta")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.4f}"


class PaperReconciliation(BaseModel):
    model_config = ConfigDict(frozen=True)

    reconciliation_id: str
    account_id: str
    portfolio_run_id: str | None = None
    trade_date: date
    status: Literal["passed", "blocked"]
    expected_cash: Decimal
    actual_cash: Decimal
    cash_difference: Decimal
    position_difference_count: int = Field(ge=0)
    details: dict[str, str] = Field(default_factory=dict)
    result_sha256: str
    created_at_utc: datetime

    @field_serializer("expected_cash", "actual_cash", "cash_difference")
    def serialize_money(self, value: Decimal) -> str:
        return f"{value:.4f}"


class PaperRunSchedule(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    enabled: bool = False
    run_time: str = "16:30"
    timezone: str = "Asia/Shanghai"
    last_scheduled_trade_date: date | None = None
    updated_at_utc: datetime
