"""Provider protocol; strategies and web code must not import concrete providers."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Protocol

from quant.data.models import (
    AdjustmentFactorRecord,
    DailyBarSourceRecord,
    DataBatch,
    Exchange,
    InstrumentRecord,
    InstrumentRef,
    PriceLimitRecord,
    ProviderCapabilities,
    TradeCalendarRecord,
    TradingStatusRecord,
)


class MarketDataProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    def capabilities(self) -> ProviderCapabilities: ...

    def get_instruments(self, as_of_date: date | None = None) -> DataBatch[InstrumentRecord]: ...

    def get_trade_calendar(
        self, exchange: Exchange, start_date: date, end_date: date
    ) -> DataBatch[TradeCalendarRecord]: ...

    def get_daily_bars(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[DailyBarSourceRecord]: ...

    def get_adjustment_factors(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
        *,
        factor_type: str = "qfq",
    ) -> DataBatch[AdjustmentFactorRecord]: ...

    def get_trading_status(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[TradingStatusRecord]: ...

    def get_price_limits(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[PriceLimitRecord]: ...
