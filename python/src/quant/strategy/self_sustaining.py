"""Point-in-time factor engine for Self-Sustaining V1.

This module is deliberately pure: callers must provide one immutable, point-in-time
input snapshot. It does not fetch data, place orders, or silently fill missing values.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ZERO = Decimal("0")
ONE = Decimal("1")
SQRT_252 = Decimal(252).sqrt()


class StrategyInputError(ValueError):
    """Input data cannot safely support a strategy decision."""


class InstrumentInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str = Field(min_length=1)
    code: str = Field(pattern=r"^\d{6}$")
    listed_date: date
    delisted_date: date | None = None
    is_st: bool = False
    industry: str = Field(min_length=1)


class BarInput(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str = Field(min_length=1)
    trade_date: date
    close: Decimal = Field(gt=0)
    turnover: Decimal = Field(ge=0)


class DividendInput(BaseModel):
    """Cash dividend event; announcement_date is mandatory for point-in-time safety."""
    model_config = ConfigDict(frozen=True)
    instrument_id: str = Field(min_length=1)
    announcement_date: date
    ex_date: date
    cash_per_share: Decimal = Field(ge=0)


class FinancialInput(BaseModel):
    """Latest financial snapshot known by announcement_date."""
    model_config = ConfigDict(frozen=True)
    instrument_id: str = Field(min_length=1)
    announcement_date: date
    roe: Decimal
    operating_cash_flow: Decimal
    debt_ratio: Decimal = Field(ge=0, le=1)


class StrategySnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)
    as_of_date: date
    trading_dates: tuple[date, ...] = Field(min_length=61)
    instruments: tuple[InstrumentInput, ...] = Field(min_length=1)
    bars: tuple[BarInput, ...]
    dividends: tuple[DividendInput, ...]
    financials: tuple[FinancialInput, ...]
    trading_status: dict[str, Literal["trading", "suspended", "unknown"]]
    minimum_average_turnover: Decimal = Field(default=Decimal("20000000"), ge=0)
    minimum_listing_sessions: int = Field(default=250, ge=1)
    minimum_valid_returns: int = Field(default=50, ge=2)

    @model_validator(mode="after")
    def validate_snapshot(self) -> StrategySnapshot:
        dates = tuple(sorted(set(self.trading_dates)))
        if dates != self.trading_dates or dates[-1] != self.as_of_date:
            raise ValueError("trading_dates must be unique, ascending, and end at as_of_date")
        if len({item.instrument_id for item in self.instruments}) != len(self.instruments):
            raise ValueError("instrument ids must be unique")
        keys = [(item.instrument_id, item.trade_date) for item in self.bars]
        if len(set(keys)) != len(keys):
            raise ValueError("daily bars must be unique by instrument/date")
        if any(item.trade_date > self.as_of_date for item in self.bars):
            raise ValueError("future daily bar is not allowed")
        if any(item.announcement_date > self.as_of_date for item in self.dividends):
            raise ValueError("future dividend announcement is not allowed")
        if any(item.announcement_date > self.as_of_date for item in self.financials):
            raise ValueError("future financial announcement is not allowed")
        return self


class FactorRow(BaseModel):
    model_config = ConfigDict(frozen=True)
    instrument_id: str
    code: str
    industry: str
    dividend_yield: Decimal
    volatility_60d: Decimal
    roe: Decimal
    operating_cash_flow: Decimal
    debt_ratio: Decimal
    dividend_rank: Decimal
    low_volatility_rank: Decimal
    quality_rank: Decimal
    composite_score: Decimal


class StrategyResult(BaseModel):
    model_config = ConfigDict(frozen=True)
    as_of_date: date
    eligible_count: int
    selected: tuple[FactorRow, ...]
    rejected: dict[str, str]


def _rank_high(values: dict[str, Decimal]) -> dict[str, Decimal]:
    """Ordinal percentile rank; ties break by stable instrument id."""
    ordered = sorted(values, key=lambda key: (-values[key], key))
    if len(ordered) == 1:
        return {ordered[0]: ONE}
    denominator = Decimal(len(ordered) - 1)
    return {key: Decimal(len(ordered) - index - 1) / denominator
            for index, key in enumerate(ordered)}


def _sample_volatility(prices: list[Decimal]) -> Decimal:
    if len(prices) < 2:
        raise StrategyInputError("insufficient price observations")
    returns = [prices[index] / prices[index - 1] - ONE for index in range(1, len(prices))]
    mean = sum(returns, ZERO) / Decimal(len(returns))
    variance = sum(((item - mean) ** 2 for item in returns), ZERO) / Decimal(len(returns) - 1)
    return variance.sqrt() * SQRT_252


def build_strategy(snapshot: StrategySnapshot, *, selection_count: int = 6) -> StrategyResult:
    """Build a ranked, fail-closed candidate list from a locked point-in-time snapshot."""
    if selection_count < 1:
        raise ValueError("selection_count must be positive")
    sessions = snapshot.trading_dates
    bars_by_id: dict[str, list[BarInput]] = {}
    for bar in snapshot.bars:
        bars_by_id.setdefault(bar.instrument_id, []).append(bar)
    for values in bars_by_id.values():
        values.sort(key=lambda item: item.trade_date)

    dividend_by_id: dict[str, Decimal] = {}
    trailing_start = snapshot.as_of_date - timedelta(days=365)
    for event in snapshot.dividends:
        if (event.announcement_date <= snapshot.as_of_date
                and trailing_start < event.ex_date <= snapshot.as_of_date):
            dividend_by_id[event.instrument_id] = (
                dividend_by_id.get(event.instrument_id, ZERO) + event.cash_per_share
            )

    financial_by_id: dict[str, FinancialInput] = {}
    for item in snapshot.financials:
        current = financial_by_id.get(item.instrument_id)
        if current is None or item.announcement_date > current.announcement_date:
            financial_by_id[item.instrument_id] = item

    rejected: dict[str, str] = {}
    provisional: dict[str, dict[str, Decimal | str]] = {}
    for instrument in snapshot.instruments:
        key = instrument.instrument_id
        if instrument.is_st:
            rejected[key] = "ST_SECURITY"
            continue
        if instrument.delisted_date is not None and instrument.delisted_date <= snapshot.as_of_date:
            rejected[key] = "DELISTED"
            continue
        listed_sessions = sum(1 for day in sessions if instrument.listed_date <= day)
        if listed_sessions < snapshot.minimum_listing_sessions:
            rejected[key] = "INSUFFICIENT_LISTING_HISTORY"
            continue
        if snapshot.trading_status.get(key) != "trading":
            rejected[key] = "NOT_TRADING_OR_STATUS_UNKNOWN"
            continue

        rows = bars_by_id.get(key, [])
        close_by_date = {row.trade_date: row.close for row in rows}
        turnover_by_date = {row.trade_date: row.turnover for row in rows}
        recent_dates = sessions[-20:]
        if any(day not in turnover_by_date for day in recent_dates):
            rejected[key] = "MISSING_20D_TURNOVER"
            continue
        average_turnover = sum((turnover_by_date[day] for day in recent_dates), ZERO) / Decimal(20)
        if average_turnover < snapshot.minimum_average_turnover:
            rejected[key] = "ILLIQUID"
            continue

        price_dates = sessions[-61:]
        if any(day not in close_by_date for day in price_dates):
            rejected[key] = "MISSING_60D_PRICE_HISTORY"
            continue
        prices = [close_by_date[day] for day in price_dates]
        volatility = _sample_volatility(prices)
        dividend = dividend_by_id.get(key, ZERO)
        if dividend <= ZERO:
            rejected[key] = "NO_TRAILING_CASH_DIVIDEND"
            continue
        dividend_yield = dividend / prices[-1]

        financial = financial_by_id.get(key)
        if financial is None:
            rejected[key] = "MISSING_POINT_IN_TIME_FINANCIALS"
            continue
        if financial.operating_cash_flow <= ZERO:
            rejected[key] = "NON_POSITIVE_OPERATING_CASH_FLOW"
            continue
        provisional[key] = {
            "code": instrument.code,
            "industry": instrument.industry,
            "dividend_yield": dividend_yield,
            "volatility_60d": volatility,
            "roe": financial.roe,
            "operating_cash_flow": financial.operating_cash_flow,
            "debt_ratio": financial.debt_ratio,
        }

    if not provisional:
        return StrategyResult(as_of_date=snapshot.as_of_date, eligible_count=0,
                              selected=(), rejected=rejected)

    dividend_ranks = _rank_high({key: Decimal(row["dividend_yield"])
                                 for key, row in provisional.items()})
    volatility_ranks = _rank_high({key: -Decimal(row["volatility_60d"])
                                   for key, row in provisional.items()})
    # Quality combines profitability, positive operating cash flow and lower leverage.
    roe_ranks = _rank_high({key: Decimal(row["roe"]) for key, row in provisional.items()})
    cash_ranks = _rank_high({key: Decimal(row["operating_cash_flow"]) for key, row in provisional.items()})
    debt_ranks = _rank_high({key: -Decimal(row["debt_ratio"]) for key, row in provisional.items()})

    result: list[FactorRow] = []
    for key, row in provisional.items():
        quality = (roe_ranks[key] + cash_ranks[key] + debt_ranks[key]) / Decimal(3)
        div_rank = dividend_ranks[key]
        low_vol_rank = volatility_ranks[key]
        score = (Decimal("0.40") * div_rank
                 + Decimal("0.40") * low_vol_rank
                 + Decimal("0.20") * quality)
        result.append(FactorRow(
            instrument_id=key, code=str(row["code"]), industry=str(row["industry"]),
            dividend_yield=Decimal(row["dividend_yield"]),
            volatility_60d=Decimal(row["volatility_60d"]),
            roe=Decimal(row["roe"]),
            operating_cash_flow=Decimal(row["operating_cash_flow"]),
            debt_ratio=Decimal(row["debt_ratio"]),
            dividend_rank=div_rank, low_volatility_rank=low_vol_rank,
            quality_rank=quality, composite_score=score,
        ))
    result.sort(key=lambda item: (-item.composite_score, item.code, item.instrument_id))
    return StrategyResult(as_of_date=snapshot.as_of_date, eligible_count=len(result),
                          selected=tuple(result[:selection_count]), rejected=rejected)
