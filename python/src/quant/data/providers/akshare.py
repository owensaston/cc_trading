"""AKShare adapter with explicit capability and source-unit metadata."""

from __future__ import annotations

import hashlib
import importlib
import json
import socket
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, TypeVar

from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from quant.data.models import (
    AdjustmentFactorRecord,
    AssetType,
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

ResultT = TypeVar("ResultT")


class _RetryableProviderFailure(RuntimeError):
    pass


def _patch_requests_timeout(timeout_seconds: float) -> None:
    """Give every AKShare requests call a socket timeout.

    AKShare's internals call requests without a timeout argument, so a hung
    connection would block the retry loop forever. Patch once per process so
    both fresh and pooled connections honor the configured deadline.
    """

    import requests

    original = requests.Session.request
    if getattr(original, "_quant_timeout_patched", False):
        return

    def request_with_timeout(
        session: requests.Session, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        kwargs.setdefault("timeout", timeout_seconds)
        return original(session, method, url, **kwargs)

    request_with_timeout._quant_timeout_patched = True  # type: ignore[attr-defined]
    requests.Session.request = request_with_timeout  # type: ignore[method-assign, assignment]


class AkshareProvider:
    """Blocking AKShare implementation intended for a dedicated worker process."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        max_retries: int = 3,
        rate_limit_seconds: float = 0.25,
        factor_rate_limit_seconds: float = 1.0,
        socket_timeout_seconds: float = 15.0,
    ) -> None:
        self._client = client
        self._max_retries = max_retries
        self._rate_limit_seconds = rate_limit_seconds
        self._factor_rate_limit_seconds = factor_rate_limit_seconds
        self._socket_timeout_seconds = socket_timeout_seconds
        self._calendar_max_date: date | None = None

    @property
    def provider_id(self) -> str:
        return "akshare"

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = importlib.import_module("akshare")
            _patch_requests_timeout(self._socket_timeout_seconds)
        return self._client

    def capabilities(self) -> ProviderCapabilities:
        exchanges = (Exchange.SSE, Exchange.SZSE, Exchange.BSE)
        return ProviderCapabilities(
            provider_id=self.provider_id,
            capabilities=(
                Capability(
                    dataset=DatasetName.INSTRUMENTS,
                    supported=True,
                    exchanges=exchanges,
                    asset_types=(AssetType.EQUITY,),
                    limitation="Historical delisted-security coverage is incomplete.",
                ),
                Capability(
                    dataset=DatasetName.TRADE_CALENDAR,
                    supported=True,
                    exchanges=exchanges,
                    max_date=self._calendar_max_date,
                    limitation="Coverage is the maximum date actually returned by AKShare.",
                ),
                Capability(
                    dataset=DatasetName.DAILY_BARS,
                    supported=True,
                    exchanges=exchanges,
                    asset_types=(AssetType.EQUITY, AssetType.ETF),
                    limitation="Sina source; volume is reported in shares.",
                ),
                Capability(
                    dataset=DatasetName.ADJUSTMENT_FACTORS,
                    supported=True,
                    exchanges=(Exchange.SSE, Exchange.SZSE),
                    asset_types=(AssetType.EQUITY,),
                    limitation="Rate limited and not claimed as full-market complete.",
                ),
                Capability(dataset=DatasetName.TRADING_STATUS, supported=False),
                Capability(dataset=DatasetName.PRICE_LIMITS, supported=False),
            ),
        )

    def _call(self, function: Callable[..., ResultT], /, **kwargs: str) -> ResultT:
        retryer = Retrying(
            stop=stop_after_attempt(self._max_retries + 1),
            wait=wait_exponential(multiplier=0.25, min=0.25, max=4),
            retry=retry_if_exception_type(_RetryableProviderFailure),
            reraise=True,
        )
        try:
            for attempt in retryer:
                with attempt:
                    try:
                        # AKShare's requests calls carry no explicit timeout; a hung
                        # connection would otherwise block the retry loop forever.
                        socket.setdefaulttimeout(self._socket_timeout_seconds)
                        return function(**kwargs)
                    except (ConnectionError, TimeoutError, OSError) as error:
                        raise _RetryableProviderFailure(str(error)) from error
        except _RetryableProviderFailure as error:
            raise ProviderError(
                ProviderErrorCode.DEPENDENCY_UNAVAILABLE,
                "AKShare dependency is temporarily unavailable.",
                retryable=True,
            ) from error
        raise AssertionError("retry loop returned no result")

    @staticmethod
    def _rows(frame: Any) -> list[dict[str, Any]]:
        try:
            rows = frame.to_dict(orient="records")
        except (AttributeError, TypeError) as error:
            raise ProviderError(
                ProviderErrorCode.INVALID_RESPONSE,
                "AKShare returned an unsupported response object.",
            ) from error
        if not isinstance(rows, list):
            raise ProviderError(
                ProviderErrorCode.INVALID_RESPONSE,
                "AKShare response could not be converted to records.",
            )
        return rows

    @staticmethod
    def _fingerprint(rows: list[dict[str, Any]]) -> str:
        columns = sorted({str(key) for row in rows for key in row})
        descriptor = {
            column: sorted(
                {
                    type(row[column]).__name__
                    for row in rows
                    if column in row and row[column] is not None
                }
            )
            for column in columns
        }
        encoded = json.dumps(
            descriptor, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _decimal(value: Any) -> Decimal:
        return Decimal(str(value))

    @staticmethod
    def _date(value: Any) -> date:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value).replace("/", "-")[:10])

    @staticmethod
    def _exchange_for_code(code: str) -> Exchange:
        if code.startswith(("4", "8", "9")) and not code.startswith(("900",)):
            return Exchange.BSE
        if code.startswith(("5", "6", "9")):
            return Exchange.SSE
        return Exchange.SZSE

    def get_instruments(self, as_of_date: date | None = None) -> DataBatch[InstrumentRecord]:
        del as_of_date
        frame = self._call(self.client.stock_info_a_code_name)
        rows = self._rows(frame)
        required = {"code", "name"}
        if rows and not required.issubset(rows[0]):
            raise ProviderError(
                ProviderErrorCode.SCHEMA_CHANGED,
                "AKShare instrument columns changed.",
                details={"required": ",".join(sorted(required))},
            )
        warnings = ["Historical delisted-security coverage remains unresolved."]
        delisted_rows: list[dict[str, Any]] = []
        delisted_endpoint = getattr(self.client, "stock_zh_a_stop_em", None)
        if callable(delisted_endpoint):
            try:
                delisted_rows = self._rows(self._call(delisted_endpoint))
            except ProviderError:
                warnings.append("AKShare delisted-security supplement was unavailable.")
        combined: dict[str, InstrumentRecord] = {}
        for row in rows:
            code = str(row["code"]).zfill(6)
            combined[code] = InstrumentRecord(
                local_code=code,
                name=str(row["name"]),
                exchange=self._exchange_for_code(code),
                asset_type=AssetType.EQUITY,
                is_st="ST" in str(row["name"]).upper(),
            )
        for row in delisted_rows:
            code_value = row.get("代码") or row.get("code")
            name_value = row.get("名称") or row.get("name")
            if code_value is None or name_value is None:
                continue
            code = str(code_value).zfill(6)
            combined.setdefault(
                code,
                InstrumentRecord(
                    local_code=code,
                    name=str(name_value),
                    exchange=self._exchange_for_code(code),
                    asset_type=AssetType.EQUITY,
                    is_st="ST" in str(name_value).upper(),
                ),
            )
        records = tuple(combined[code] for code in sorted(combined))
        raw_rows = rows + delisted_rows
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.INSTRUMENTS,
            endpoint="stock_info_a_code_name",
            source_schema_fingerprint=self._fingerprint(raw_rows),
            records=records,
            raw_records=tuple(raw_rows),
            warnings=tuple(warnings),
        )

    def get_trade_calendar(
        self, exchange: Exchange, start_date: date, end_date: date
    ) -> DataBatch[TradeCalendarRecord]:
        frame = self._call(self.client.tool_trade_date_hist_sina)
        rows = self._rows(frame)
        if rows and "trade_date" not in rows[0]:
            raise ProviderError(
                ProviderErrorCode.SCHEMA_CHANGED,
                "AKShare calendar column changed.",
            )
        returned_dates = [self._date(row["trade_date"]) for row in rows]
        self._calendar_max_date = max(returned_dates, default=None)
        if self._calendar_max_date is None or end_date > self._calendar_max_date:
            raise ProviderError(
                ProviderErrorCode.UNSUPPORTED_COVERAGE,
                "Requested calendar range exceeds dates actually returned by AKShare.",
                details={
                    "max_date": (
                        self._calendar_max_date.isoformat()
                        if self._calendar_max_date is not None
                        else "none"
                    )
                },
            )
        records = tuple(
            TradeCalendarRecord(exchange=exchange, trade_date=value)
            for value in returned_dates
            if start_date <= value <= end_date
        )
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.TRADE_CALENDAR,
            endpoint="tool_trade_date_hist_sina",
            request_parameters={
                "exchange": exchange.value,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
            },
            source_schema_fingerprint=self._fingerprint(rows),
            records=records,
            raw_records=tuple(rows),
        )

    def get_daily_bars(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[DailyBarSourceRecord]:
        all_rows: list[dict[str, Any]] = []
        records: list[DailyBarSourceRecord] = []
        used_endpoints: set[str] = set()
        for instrument in instruments:
            time.sleep(self._rate_limit_seconds)
            symbol_prefix = {
                Exchange.SSE: "sh",
                Exchange.SZSE: "sz",
                Exchange.BSE: "bj",
            }[instrument.exchange]
            if instrument.asset_type == AssetType.ETF:
                frame = self._call(
                    self.client.fund_etf_hist_sina, symbol=f"{symbol_prefix}{instrument.local_code}"
                )
                used_endpoints.add("fund_etf_hist_sina")
            else:
                frame = self._call(
                    self.client.stock_zh_a_daily,
                    symbol=f"{symbol_prefix}{instrument.local_code}",
                    start_date=(start_date - timedelta(days=15)).strftime("%Y%m%d"),
                    end_date=end_date.strftime("%Y%m%d"),
                    adjust="",
                )
                used_endpoints.add("stock_zh_a_daily")
            rows = self._rows(frame)
            required = {"date", "open", "high", "low", "close", "volume"}
            if rows and not required.issubset(rows[0]):
                raise ProviderError(
                    ProviderErrorCode.SCHEMA_CHANGED,
                    f"AKShare {instrument.asset_type.value} daily-bar columns changed.",
                    details={"instrument": instrument.local_code},
                )
            ordered = sorted(
                (row for row in rows if self._date(row["date"]) <= end_date),
                key=lambda row: self._date(row["date"]),
            )
            previous_close: Decimal | None = None
            for row in ordered:
                trade_date = self._date(row["date"])
                close = self._decimal(row["close"])
                if trade_date >= start_date:
                    records.append(
                        DailyBarSourceRecord(
                            local_code=instrument.local_code,
                            exchange=instrument.exchange,
                            asset_type=instrument.asset_type,
                            trade_date=trade_date,
                            open=self._decimal(row["open"]),
                            high=self._decimal(row["high"]),
                            low=self._decimal(row["low"]),
                            close=close,
                            prev_close=previous_close,
                            volume=self._decimal(row["volume"]),
                            turnover=self._decimal(row.get("amount") or 0),
                            volume_unit="shares",
                        )
                    )
                    all_rows.append(row)
                previous_close = close
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.DAILY_BARS,
            endpoint="|".join(sorted(used_endpoints)),
            request_parameters={
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "instruments": ",".join(item.local_code for item in instruments),
                "volume_conversion": "shares-as-is",
            },
            source_schema_fingerprint=self._fingerprint(all_rows),
            records=tuple(records),
            raw_records=tuple(all_rows),
        )

    def get_adjustment_factors(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
        *,
        factor_type: Literal["qfq", "hfq"] = "qfq",
    ) -> DataBatch[AdjustmentFactorRecord]:
        if factor_type not in {"qfq", "hfq"}:
            raise ValueError("factor_type must be qfq or hfq")
        all_rows: list[dict[str, Any]] = []
        records: list[AdjustmentFactorRecord] = []
        for instrument in instruments:
            if instrument.asset_type != AssetType.EQUITY:
                raise ProviderError(
                    ProviderErrorCode.UNSUPPORTED_CAPABILITY,
                    "AKShare factor endpoint is not enabled for ETFs.",
                )
            time.sleep(self._factor_rate_limit_seconds)
            symbol_prefix = "sh" if instrument.exchange == Exchange.SSE else "sz"
            frame = self._call(
                self.client.stock_zh_a_daily,
                symbol=f"{symbol_prefix}{instrument.local_code}",
                start_date=start_date.strftime("%Y%m%d"),
                end_date=end_date.strftime("%Y%m%d"),
                adjust=f"{factor_type}-factor",
            )
            rows = self._rows(frame)
            factor_column = f"{factor_type}_factor"
            if rows and not {"date", factor_column}.issubset(rows[0]):
                raise ProviderError(
                    ProviderErrorCode.SCHEMA_CHANGED,
                    "AKShare adjustment-factor columns changed.",
                )
            for row in rows:
                effective_date = self._date(row["date"])
                # Sina prepends a 1900-01-01 baseline-factor row to every
                # response; it is not a trading-day factor and must not be
                # published inside the requested window.
                if effective_date < start_date or effective_date > end_date:
                    continue
                source_factor = self._decimal(row[factor_column])
                canonical_multiplier = (
                    Decimal(1) / source_factor if factor_type == "qfq" else source_factor
                )
                records.append(
                    AdjustmentFactorRecord(
                        local_code=instrument.local_code,
                        exchange=instrument.exchange,
                        effective_date=effective_date,
                        factor=canonical_multiplier,
                        factor_type=factor_type,
                    )
                )
            all_rows.extend(rows)
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.ADJUSTMENT_FACTORS,
            endpoint="stock_zh_a_daily",
            request_parameters={"factor_type": factor_type},
            source_schema_fingerprint=self._fingerprint(all_rows),
            records=tuple(records),
            raw_records=tuple(all_rows),
            warnings=(
                "Full-market adjustment-factor completeness is not claimed.",
                "Factors are normalized to research_price = real_price * factor.",
            ),
        )

    def get_trading_status(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[TradingStatusRecord]:
        del instruments, start_date, end_date
        raise ProviderError(
            ProviderErrorCode.UNSUPPORTED_CAPABILITY,
            "AKShare trading-status publication is not enabled; absence is not suspension.",
        )

    def get_price_limits(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[PriceLimitRecord]:
        del instruments, start_date, end_date
        raise ProviderError(
            ProviderErrorCode.UNSUPPORTED_CAPABILITY,
            "AKShare point-in-time price-limit publication is not enabled.",
        )
