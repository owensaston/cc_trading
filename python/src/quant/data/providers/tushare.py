"""Tushare supplementary provider for cross-source verification.

The adapter talks directly to the Tushare HTTP API (no SDK dependency) and
reuses the credential-safe pattern: the token never leaves the provider and is
never logged. Tushare credit tiers vary by interface; capabilities declare the
required tier so a low-credit token fails with a structured error instead of an
empty success. ``suspend_d`` only lists confirmed suspension days, so the
provider fills every trading day from the Tushare calendar and treats days
without a suspension record as trading.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, cast

import requests
from pydantic import SecretStr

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

API_URL = "https://api.tushare.pro"
HttpPost = Callable[[str, str, dict[str, Any], str | None], dict[str, Any]]


def _ts_code(local_code: str, exchange: Exchange) -> str:
    suffix = {"SSE": "SH", "SZSE": "SZ", "BSE": "BJ"}[exchange.value]
    return f"{local_code}.{suffix}"


def _parse_code(ts_code: str) -> tuple[str, Exchange]:
    code, suffix = ts_code.split(".")
    exchange = {"SH": Exchange.SSE, "SZ": Exchange.SZSE, "BJ": Exchange.BSE}[suffix]
    return code, exchange


class TushareProvider:
    """Blocking Tushare adapter; inject ``http_post`` for tests."""

    def __init__(
        self,
        token: SecretStr | None = None,
        *,
        http_post: HttpPost | None = None,
        max_retries: int = 3,
        rate_limit_seconds: float = 0.25,
        socket_timeout_seconds: float = 15.0,
    ) -> None:
        self._token = token
        self._http_post = http_post or self._default_http_post
        self._max_retries = max_retries
        self._rate_limit_seconds = rate_limit_seconds
        self._socket_timeout_seconds = socket_timeout_seconds
        self._calendar_max_date: date | None = None

    @property
    def provider_id(self) -> str:
        return "tushare"

    @property
    def enabled(self) -> bool:
        return self._token is not None and bool(self._token.get_secret_value())

    def capabilities(self) -> ProviderCapabilities:
        enabled = self.enabled
        tier_note = "Requires Tushare credits beyond the free 120-point tier."
        return ProviderCapabilities(
            provider_id=self.provider_id,
            enabled=enabled,
            disabled_reason=None if enabled else "TUSHARE_TOKEN is not configured.",
            capabilities=(
                Capability(
                    dataset=DatasetName.INSTRUMENTS,
                    supported=enabled,
                    exchanges=(Exchange.SSE, Exchange.SZSE, Exchange.BSE),
                    asset_types=(),
                    limitation=tier_note + " stock_basic (list/delist/ST).",
                ),
                Capability(
                    dataset=DatasetName.TRADE_CALENDAR,
                    supported=enabled,
                    exchanges=(Exchange.SSE, Exchange.SZSE, Exchange.BSE),
                    max_date=self._calendar_max_date,
                    limitation=tier_note + " trade_cal.",
                ),
                Capability(
                    dataset=DatasetName.DAILY_BARS,
                    supported=enabled,
                    exchanges=(Exchange.SSE, Exchange.SZSE, Exchange.BSE),
                    asset_types=(),
                    limitation="daily requires only the free 120-point tier; volume in lots.",
                ),
                Capability(
                    dataset=DatasetName.ADJUSTMENT_FACTORS,
                    supported=enabled,
                    exchanges=(Exchange.SSE, Exchange.SZSE, Exchange.BSE),
                    asset_types=(),
                    limitation="adj_factor requires only the free 120-point tier.",
                ),
                Capability(
                    dataset=DatasetName.TRADING_STATUS,
                    supported=enabled,
                    exchanges=(Exchange.SSE, Exchange.SZSE),
                    limitation=tier_note + " suspend_d; non-listed days are trading.",
                ),
                Capability(
                    dataset=DatasetName.PRICE_LIMITS,
                    supported=enabled,
                    exchanges=(Exchange.SSE, Exchange.SZSE),
                    limitation=tier_note + " stk_limit.",
                ),
            ),
        )

    def _default_http_post(
        self, api_name: str, token: str, params: dict[str, Any], fields: str | None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"api_name": api_name, "token": token, "params": params}
        if fields:
            payload["fields"] = fields
        response = requests.post(API_URL, json=payload, timeout=self._socket_timeout_seconds)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ProviderError(
                ProviderErrorCode.INVALID_RESPONSE, "Tushare response is not a JSON object."
            )
        return body

    def _call(
        self, api_name: str, params: dict[str, Any], fields: str | None = None
    ) -> list[dict[str, Any]]:
        if not self.enabled:
            raise ProviderError(
                ProviderErrorCode.AUTHENTICATION_REQUIRED,
                "Tushare token is not configured.",
            )
        assert self._token is not None
        last_error: Exception | None = None
        for _ in range(self._max_retries + 1):
            try:
                payload = self._http_post(
                    api_name, self._token.get_secret_value(), params, fields
                )
            except (requests.RequestException, ValueError) as error:
                last_error = error
                time.sleep(min(4.0, 0.5 * (2 ** 0)))
                continue
            code = payload.get("code")
            if code != 0:
                message = str(payload.get("msg", "Tushare request failed."))
                error_code = self._map_error_code(int(code or 0), message)
                raise ProviderError(
                    error_code, message, details={"api": api_name, "code": str(code)}
                )
            data = payload.get("data")
            if not isinstance(data, dict) or "fields" not in data or "items" not in data:
                raise ProviderError(
                    ProviderErrorCode.INVALID_RESPONSE,
                    "Tushare response shape changed.",
                    details={"api": api_name},
                )
            rows: list[dict[str, Any]] = []
            for item in data["items"]:
                row: dict[str, Any] = {}
                for field, value in zip(data["fields"], item, strict=False):
                    row[field] = value
                rows.append(row)
            return rows
        raise ProviderError(
            ProviderErrorCode.DEPENDENCY_UNAVAILABLE,
            f"Tushare request failed after retries: {last_error}",
            retryable=True,
        )

    @staticmethod
    def _map_error_code(code: int, message: str) -> ProviderErrorCode:
        if code in {40101, 40002}:
            return ProviderErrorCode.AUTHENTICATION_REQUIRED
        if code in {40203, 40301, 40302}:
            return ProviderErrorCode.UNSUPPORTED_CAPABILITY
        if code in {40003, 40004, 40005, 40007} or "频率超限" in message or "频次" in message:
            return ProviderErrorCode.RATE_LIMITED
        if code > 0:
            return ProviderErrorCode.UNSUPPORTED_CAPABILITY
        return ProviderErrorCode.DEPENDENCY_UNAVAILABLE

    def get_instruments(self, as_of_date: date | None = None) -> DataBatch[InstrumentRecord]:
        del as_of_date
        rows = self._call(
            "stock_basic",
            {"list_status": "L", "fields": "ts_code,name,exchange,list_date,delist_date,is_st"},
        )
        records: list[InstrumentRecord] = []
        for row in rows:
            local_code, exchange = _parse_code(str(row["ts_code"]))
            records.append(InstrumentRecord(
                local_code=local_code,
                name=str(row["name"]),
                exchange=exchange,
                asset_type=AssetType.EQUITY,
                is_st=str(row.get("is_st", "N")) in {"Y", "1"},
                listed_date=_date_or_none(row.get("list_date")),
                delisted_date=_date_or_none(row.get("delist_date")),
            ))
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.INSTRUMENTS,
            endpoint="stock_basic",
            source_schema_fingerprint=_fingerprint(rows),
            records=tuple(records),
            raw_records=tuple(rows),
        )

    def get_trade_calendar(
        self, exchange: Exchange, start_date: date, end_date: date
    ) -> DataBatch[TradeCalendarRecord]:
        rows = self._call(
            "trade_cal",
            {"exchange": exchange.value, "start_date": start_date.strftime("%Y%m%d"),
             "end_date": end_date.strftime("%Y%m%d")},
        )
        records = [
            TradeCalendarRecord(
                exchange=exchange,
                trade_date=datetime.strptime(str(row["cal_date"]), "%Y%m%d").date(),
                is_open=bool(int(row["is_open"])),
            )
            for row in rows
        ]
        returned = [record.trade_date for record in records if record.is_open]
        if returned:
            self._calendar_max_date = max(returned)
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.TRADE_CALENDAR,
            endpoint="trade_cal",
            source_schema_fingerprint=_fingerprint(rows),
            records=tuple(records),
            raw_records=tuple(rows),
        )

    def get_daily_bars(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[DailyBarSourceRecord]:
        records: list[DailyBarSourceRecord] = []
        all_rows: list[dict[str, Any]] = []
        for instrument in instruments:
            time.sleep(self._rate_limit_seconds)
            rows = self._call(
                "daily",
                {"ts_code": _ts_code(instrument.local_code, instrument.exchange),
                 "start_date": start_date.strftime("%Y%m%d"),
                 "end_date": end_date.strftime("%Y%m%d")},
            )
            ordered = sorted(rows, key=lambda row: str(row["trade_date"]))
            previous_close: Decimal | None = None
            for row in ordered:
                close = Decimal(str(row["close"]))
                records.append(DailyBarSourceRecord(
                    local_code=instrument.local_code,
                    exchange=instrument.exchange,
                    asset_type=instrument.asset_type,
                    trade_date=datetime.strptime(str(row["trade_date"]), "%Y%m%d").date(),
                    open=Decimal(str(row["open"])),
                    high=Decimal(str(row["high"])),
                    low=Decimal(str(row["low"])),
                    close=close,
                    prev_close=previous_close or (
                        Decimal(str(row["pre_close"])) if row.get("pre_close") else None
                    ),
                    volume=Decimal(str(row["vol"])) * 100,
                    turnover=Decimal(str(row["amount"])) * 1000,
                    volume_unit="shares",
                ))
                previous_close = close
            all_rows.extend(rows)
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.DAILY_BARS,
            endpoint="daily",
            source_schema_fingerprint=_fingerprint(all_rows),
            records=tuple(records),
            raw_records=tuple(all_rows),
        )

    def get_adjustment_factors(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
        *,
        factor_type: str = "qfq",
    ) -> DataBatch[AdjustmentFactorRecord]:
        if factor_type not in {"qfq", "hfq"}:
            raise ValueError("factor_type must be qfq or hfq")
        records: list[AdjustmentFactorRecord] = []
        all_rows: list[dict[str, Any]] = []
        for instrument in instruments:
            time.sleep(self._rate_limit_seconds)
            rows = self._call(
                "adj_factor",
                {"ts_code": _ts_code(instrument.local_code, instrument.exchange),
                 "start_date": start_date.strftime("%Y%m%d"),
                 "end_date": end_date.strftime("%Y%m%d")},
                fields="ts_code,trade_date,adj_factor,qfq_factor,hfq_factor",
            )
            normalized = self._normalize_factors(
                rows, instrument.local_code, instrument.exchange, factor_type
            )
            for row in normalized:
                records.append(AdjustmentFactorRecord(
                    local_code=instrument.local_code,
                    exchange=instrument.exchange,
                    effective_date=row["trade_date"],
                    factor=row["factor"],
                    factor_type=cast(Literal["qfq", "hfq"], factor_type),
                ))
            all_rows.extend(rows)
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.ADJUSTMENT_FACTORS,
            endpoint="adj_factor",
            source_schema_fingerprint=_fingerprint(all_rows),
            records=tuple(records),
            raw_records=tuple(all_rows),
        )

    @staticmethod
    def _normalize_factors(
        rows: list[dict[str, Any]],
        local_code: str,
        exchange: Exchange,
        factor_type: str,
    ) -> list[dict[str, Any]]:
        """Map Tushare factor columns to the canonical ``research = real * factor``.

        When the derived qfq/hfq columns are absent (lower credit tiers), the
        raw ``adj_factor`` series is converted: qfq uses the window's latest
        factor as the base, hfq uses ``adj_factor`` directly.
        """

        if not rows:
            return []
        ordered = sorted(rows, key=lambda row: str(row["trade_date"]))
        direct = f"{factor_type}_factor"
        if direct in ordered[0]:
            return [{
                "trade_date": datetime.strptime(str(row["trade_date"]), "%Y%m%d").date(),
                "factor": Decimal(str(row[direct])),
            } for row in ordered]
        if "adj_factor" not in ordered[0]:
            raise ProviderError(
                ProviderErrorCode.SCHEMA_CHANGED,
                "Tushare adj_factor columns changed.",
                details={"instrument": local_code},
            )
        base = Decimal(str(ordered[-1]["adj_factor"]))
        if base == 0:
            raise ProviderError(
                ProviderErrorCode.INVALID_RESPONSE,
                "Tushare adj_factor series is degenerate.",
                details={"instrument": local_code},
            )
        return [{
            "trade_date": datetime.strptime(str(row["trade_date"]), "%Y%m%d").date(),
            "factor": (
                Decimal(str(row["adj_factor"])) / base
                if factor_type == "qfq"
                else Decimal(str(row["adj_factor"]))
            ),
        } for row in ordered]

    def get_trading_status(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[TradingStatusRecord]:
        calendar_rows = self._call(
            "trade_cal",
            {"exchange": "SSE", "start_date": start_date.strftime("%Y%m%d"),
             "end_date": end_date.strftime("%Y%m%d")},
        )
        trading_days = sorted(
            datetime.strptime(str(row["cal_date"]), "%Y%m%d").date()
            for row in calendar_rows if int(row["is_open"]) == 1
        )
        suspended: set[tuple[str, date]] = set()
        all_rows: list[dict[str, Any]] = []
        for instrument in instruments:
            time.sleep(self._rate_limit_seconds)
            rows = self._call(
                "suspend_d",
                {"ts_code": _ts_code(instrument.local_code, instrument.exchange),
                 "start_date": start_date.strftime("%Y%m%d"),
                 "end_date": end_date.strftime("%Y%m%d")},
            )
            for row in rows:
                if str(row.get("suspend_type", "S")) != "N":
                    suspended.add((
                        instrument.local_code,
                        datetime.strptime(str(row["trade_date"]), "%Y%m%d").date(),
                    ))
            all_rows.extend(rows)
        records = [
            TradingStatusRecord(
                local_code=instrument.local_code,
                exchange=instrument.exchange,
                asset_type=instrument.asset_type,
                trade_date=day,
                status="suspended" if (instrument.local_code, day) in suspended else "trading",
            )
            for instrument in instruments
            for day in trading_days
        ]
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.TRADING_STATUS,
            endpoint="suspend_d|trade_cal",
            source_schema_fingerprint=_fingerprint(all_rows),
            records=tuple(records),
            raw_records=tuple(all_rows),
            warnings=(
                "Tushare suspend_d lists confirmed suspension days only; "
                "all other trading days are reported as trading.",
            ),
        )

    def get_price_limits(
        self,
        instruments: Sequence[InstrumentRef],
        start_date: date,
        end_date: date,
    ) -> DataBatch[PriceLimitRecord]:
        records: list[PriceLimitRecord] = []
        all_rows: list[dict[str, Any]] = []
        for instrument in instruments:
            time.sleep(self._rate_limit_seconds)
            rows = self._call(
                "stk_limit",
                {"ts_code": _ts_code(instrument.local_code, instrument.exchange),
                 "start_date": start_date.strftime("%Y%m%d"),
                 "end_date": end_date.strftime("%Y%m%d")},
            )
            for row in rows:
                records.append(PriceLimitRecord(
                    local_code=instrument.local_code,
                    exchange=instrument.exchange,
                    asset_type=instrument.asset_type,
                    trade_date=datetime.strptime(str(row["trade_date"]), "%Y%m%d").date(),
                    upper_limit=Decimal(str(row["up_limit"])),
                    lower_limit=Decimal(str(row["down_limit"])),
                    rule_version="tushare",
                ))
            all_rows.extend(rows)
        return DataBatch(
            provider_id=self.provider_id,
            dataset=DatasetName.PRICE_LIMITS,
            endpoint="stk_limit",
            source_schema_fingerprint=_fingerprint(all_rows),
            records=tuple(records),
            raw_records=tuple(all_rows),
        )


def _date_or_none(value: Any) -> date | None:
    if value in (None, "", "None"):
        return None
    return datetime.strptime(str(value), "%Y%m%d").date()


def _fingerprint(rows: list[dict[str, Any]]) -> str:
    columns = sorted({str(key) for row in rows for key in row})
    descriptor = {
        column: sorted({type(row[column]).__name__ for row in rows
                        if column in row and row[column] is not None})
        for column in columns
    }
    encoded = json.dumps(
        descriptor, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()
