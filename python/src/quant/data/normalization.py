"""Deterministic conversion from provider records to canonical Arrow tables."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import pyarrow as pa

from quant.data.models import (
    AdjustmentFactorRecord,
    AssetType,
    CorporateActionRecord,
    DailyBarSourceRecord,
    DataBatch,
    DatasetName,
    InstrumentRecord,
    InstrumentRef,
    PriceLimitRecord,
    TradeCalendarRecord,
    TradingStatusRecord,
)
from quant.data.schemas import schema_for

PRICE_QUANTUM = Decimal("0.0001")
FACTOR_QUANTUM = Decimal("0.0000000001")

InstrumentResolver = Callable[[InstrumentRef, str | None, date | None, date | None, bool], str]


def quantize_price(value: Decimal) -> Decimal:
    return value.quantize(PRICE_QUANTUM, rounding=ROUND_HALF_UP)


def quantize_factor(value: Decimal) -> Decimal:
    return value.quantize(FACTOR_QUANTUM, rounding=ROUND_HALF_UP)


def _canonical_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _canonical_value(value[key]) for key in sorted(value)}
    if isinstance(value, list | tuple):
        return [_canonical_value(item) for item in value]
    return value


def content_fingerprint(rows: list[dict[str, Any]]) -> str:
    canonical = [
        _canonical_value(
            {key: value for key, value in row.items() if key not in {"ingested_at_utc"}}
        )
        for row in rows
    ]
    payload = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def normalize_batch(
    batch: DataBatch[Any],
    resolve_instrument: InstrumentResolver,
) -> tuple[pa.Table, str]:
    """Normalize a supported provider batch and return table plus content fingerprint."""

    rows: list[dict[str, Any]]
    if batch.dataset == DatasetName.INSTRUMENTS:
        rows = _normalize_instruments(batch, resolve_instrument)
    elif batch.dataset == DatasetName.TRADE_CALENDAR:
        rows = _normalize_calendar(batch)
    elif batch.dataset == DatasetName.DAILY_BARS:
        rows = _normalize_daily_bars(batch, resolve_instrument)
    elif batch.dataset == DatasetName.ADJUSTMENT_FACTORS:
        rows = _normalize_factors(batch, resolve_instrument)
    elif batch.dataset == DatasetName.TRADING_STATUS:
        rows = _normalize_trading_status(batch, resolve_instrument)
    elif batch.dataset == DatasetName.PRICE_LIMITS:
        rows = _normalize_price_limits(batch, resolve_instrument)
    elif batch.dataset == DatasetName.CORPORATE_ACTIONS:
        rows = _normalize_corporate_actions(batch, resolve_instrument)
    else:
        raise ValueError(f"Normalization is not implemented for {batch.dataset.value}.")
    rows.sort(key=_sort_key(batch.dataset))
    fingerprint = content_fingerprint(rows)
    table = pa.Table.from_pylist(rows, schema=schema_for(batch.dataset))
    return table, fingerprint


def _normalize_instruments(
    batch: DataBatch[Any], resolve_instrument: InstrumentResolver
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in batch.records:
        record = InstrumentRecord.model_validate(item)
        reference = InstrumentRef(
            local_code=record.local_code,
            exchange=record.exchange,
            asset_type=record.asset_type,
        )
        instrument_id = resolve_instrument(
            reference,
            record.name,
            record.listed_date,
            record.delisted_date,
            record.is_st,
        )
        rows.append(
            {
                "instrument_id": instrument_id,
                "exchange": record.exchange.value,
                "local_code": record.local_code,
                "name": record.name,
                "asset_type": record.asset_type.value,
                "listed_date": record.listed_date,
                "delisted_date": record.delisted_date,
                "is_st": record.is_st,
                "source": batch.provider_id,
                "ingested_at_utc": batch.received_at_utc,
            }
        )
    return rows


def _normalize_calendar(batch: DataBatch[Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in batch.records:
        record = TradeCalendarRecord.model_validate(item)
        rows.append(
            {
                "exchange": record.exchange.value,
                "trade_date": record.trade_date,
                "is_open": record.is_open,
                "source": batch.provider_id,
                "ingested_at_utc": batch.received_at_utc,
            }
        )
    return rows


def _normalize_daily_bars(
    batch: DataBatch[Any], resolve_instrument: InstrumentResolver
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in batch.records:
        record = DailyBarSourceRecord.model_validate(item)
        reference = InstrumentRef(
            local_code=record.local_code,
            exchange=record.exchange,
            asset_type=record.asset_type,
        )
        instrument_id = resolve_instrument(reference, None, None, None, False)
        shares = record.volume * (100 if record.volume_unit == "lots" else 1)
        if shares != shares.to_integral_value():
            raise ValueError(f"Non-integral share volume for {record.local_code}.")
        rows.append(
            {
                "instrument_id": instrument_id,
                "exchange": record.exchange.value,
                "asset_type": record.asset_type.value,
                "trade_date": record.trade_date,
                "open": quantize_price(record.open),
                "high": quantize_price(record.high),
                "low": quantize_price(record.low),
                "close": quantize_price(record.close),
                "prev_close": (
                    quantize_price(record.prev_close) if record.prev_close is not None else None
                ),
                "volume": int(shares),
                "turnover": quantize_price(record.turnover),
                "source": batch.provider_id,
                "source_revision": record.source_revision,
                "ingested_at_utc": batch.received_at_utc,
            }
        )
    return rows


def _normalize_factors(
    batch: DataBatch[Any], resolve_instrument: InstrumentResolver
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in batch.records:
        record = AdjustmentFactorRecord.model_validate(item)
        reference = InstrumentRef(
            local_code=record.local_code,
            exchange=record.exchange,
            asset_type=AssetType.EQUITY,
        )
        instrument_id = resolve_instrument(reference, None, None, None, False)
        rows.append(
            {
                "instrument_id": instrument_id,
                "exchange": record.exchange.value,
                "effective_date": record.effective_date,
                "factor": quantize_factor(record.factor),
                "factor_type": record.factor_type,
                "source": batch.provider_id,
                "ingested_at_utc": batch.received_at_utc,
            }
        )
    return rows


def _normalize_trading_status(
    batch: DataBatch[Any], resolve_instrument: InstrumentResolver
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in batch.records:
        record = TradingStatusRecord.model_validate(item)
        instrument_id = resolve_instrument(
            InstrumentRef(
                local_code=record.local_code,
                exchange=record.exchange,
                asset_type=record.asset_type,
            ),
            None,
            None,
            None,
            False,
        )
        rows.append(
            {
                "instrument_id": instrument_id,
                "exchange": record.exchange.value,
                "asset_type": record.asset_type.value,
                "trade_date": record.trade_date,
                "status": record.status,
                "source": batch.provider_id,
                "ingested_at_utc": batch.received_at_utc,
            }
        )
    return rows


def _normalize_price_limits(
    batch: DataBatch[Any], resolve_instrument: InstrumentResolver
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in batch.records:
        record = PriceLimitRecord.model_validate(item)
        instrument_id = resolve_instrument(
            InstrumentRef(
                local_code=record.local_code,
                exchange=record.exchange,
                asset_type=record.asset_type,
            ),
            None,
            None,
            None,
            False,
        )
        rows.append(
            {
                "instrument_id": instrument_id,
                "exchange": record.exchange.value,
                "asset_type": record.asset_type.value,
                "trade_date": record.trade_date,
                "upper_limit": quantize_price(record.upper_limit),
                "lower_limit": quantize_price(record.lower_limit),
                "rule_version": record.rule_version,
                "source": batch.provider_id,
                "ingested_at_utc": batch.received_at_utc,
            }
        )
    return rows


def _normalize_corporate_actions(
    batch: DataBatch[Any], resolve_instrument: InstrumentResolver
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in batch.records:
        record = CorporateActionRecord.model_validate(item)
        instrument_id = resolve_instrument(
            InstrumentRef(
                local_code=record.local_code,
                exchange=record.exchange,
                asset_type=record.asset_type,
            ),
            None,
            None,
            None,
            False,
        )
        rows.append(
            {
                "instrument_id": instrument_id,
                "exchange": record.exchange.value,
                "asset_type": record.asset_type.value,
                "effective_date": record.effective_date,
                "action_type": record.action_type,
                "cash_per_share": (
                    quantize_price(record.cash_per_share)
                    if record.cash_per_share is not None
                    else None
                ),
                "share_ratio": (
                    quantize_factor(record.share_ratio)
                    if record.share_ratio is not None
                    else None
                ),
                "source": batch.provider_id,
                "ingested_at_utc": batch.received_at_utc,
            }
        )
    return rows


def _sort_key(dataset: DatasetName) -> Callable[[dict[str, Any]], tuple[str, str]]:
    if dataset == DatasetName.INSTRUMENTS:
        return lambda row: (str(row["exchange"]), str(row["local_code"]))
    if dataset == DatasetName.TRADE_CALENDAR:
        return lambda row: (str(row["exchange"]), str(row["trade_date"]))
    date_field = (
        "effective_date"
        if dataset in {DatasetName.ADJUSTMENT_FACTORS, DatasetName.CORPORATE_ACTIONS}
        else "trade_date"
    )
    return lambda row: (str(row["instrument_id"]), str(row[date_field]))
