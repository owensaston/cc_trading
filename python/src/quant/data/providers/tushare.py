"""Credential-safe Tushare capability skeleton for milestone 2."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NoReturn

from pydantic import SecretStr

from quant.data.models import (
    AdjustmentFactorRecord,
    Capability,
    DailyBarSourceRecord,
    DataBatch,
    DatasetName,
    Exchange,
    InstrumentRecord,
    InstrumentRef,
    PriceLimitRecord,
    ProviderCapabilities,
    ProviderError,
    ProviderErrorCode,
    TradeCalendarRecord,
    TradingStatusRecord,
)


class TushareProvider:
    """Declares the future adapter without requiring a token during M2."""

    def __init__(self, token: SecretStr | None = None) -> None:
        self._token = token

    @property
    def provider_id(self) -> str:
        return "tushare"

    def capabilities(self) -> ProviderCapabilities:
        enabled = self._token is not None and bool(self._token.get_secret_value())
        return ProviderCapabilities(
            provider_id=self.provider_id,
            enabled=enabled,
            disabled_reason=None if enabled else "TUSHARE_TOKEN is not configured.",
            capabilities=tuple(
                Capability(dataset=dataset, supported=False, limitation="M2 framework only.")
                for dataset in (
                    DatasetName.INSTRUMENTS,
                    DatasetName.TRADE_CALENDAR,
                    DatasetName.DAILY_BARS,
                    DatasetName.ADJUSTMENT_FACTORS,
                    DatasetName.TRADING_STATUS,
                    DatasetName.PRICE_LIMITS,
                )
            ),
        )

    def _unsupported(self) -> NoReturn:
        code = (
            ProviderErrorCode.UNSUPPORTED_CAPABILITY
            if self._token is not None
            else ProviderErrorCode.AUTHENTICATION_REQUIRED
        )
        raise ProviderError(code, "Tushare live collection is not enabled in milestone 2.")

    def get_instruments(self, as_of_date: date | None = None) -> DataBatch[InstrumentRecord]:
        del as_of_date
        self._unsupported()

    def get_trade_calendar(
        self, exchange: Exchange, start_date: date, end_date: date
    ) -> DataBatch[TradeCalendarRecord]:
        del exchange, start_date, end_date
        self._unsupported()

    def get_daily_bars(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[DailyBarSourceRecord]:
        del instruments, start_date, end_date
        self._unsupported()

    def get_adjustment_factors(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
        *,
        factor_type: str = "qfq",
    ) -> DataBatch[AdjustmentFactorRecord]:
        del instruments, start_date, end_date, factor_type
        self._unsupported()

    def get_trading_status(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[TradingStatusRecord]:
        del instruments, start_date, end_date
        self._unsupported()

    def get_price_limits(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[PriceLimitRecord]:
        del instruments, start_date, end_date
        self._unsupported()
