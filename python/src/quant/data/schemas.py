"""Canonical Arrow schemas shared by normalization and publication."""

from __future__ import annotations

import pyarrow as pa

from quant.data.models import DatasetName

UTC_TIMESTAMP = pa.timestamp("us", tz="UTC")
PRICE = pa.decimal128(20, 4)
LARGE_PRICE = pa.decimal128(24, 4)
FACTOR = pa.decimal128(24, 10)

SCHEMAS: dict[DatasetName, pa.Schema] = {
    DatasetName.INSTRUMENTS: pa.schema(
        [
            ("instrument_id", pa.string(), False),
            ("exchange", pa.string(), False),
            ("local_code", pa.string(), False),
            ("name", pa.string(), False),
            ("asset_type", pa.string(), False),
            ("listed_date", pa.date32(), True),
            ("delisted_date", pa.date32(), True),
            ("is_st", pa.bool_(), False),
            ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ]
    ),
    DatasetName.TRADE_CALENDAR: pa.schema(
        [
            ("exchange", pa.string(), False),
            ("trade_date", pa.date32(), False),
            ("is_open", pa.bool_(), False),
            ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ]
    ),
    DatasetName.DAILY_BARS: pa.schema(
        [
            ("instrument_id", pa.string(), False),
            ("exchange", pa.string(), False),
            ("asset_type", pa.string(), False),
            ("trade_date", pa.date32(), False),
            ("open", PRICE, False),
            ("high", PRICE, False),
            ("low", PRICE, False),
            ("close", PRICE, False),
            ("prev_close", PRICE, True),
            ("volume", pa.int64(), False),
            ("turnover", LARGE_PRICE, False),
            ("source", pa.string(), False),
            ("source_revision", pa.string(), True),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ]
    ),
    DatasetName.ADJUSTMENT_FACTORS: pa.schema(
        [
            ("instrument_id", pa.string(), False),
            ("exchange", pa.string(), False),
            ("effective_date", pa.date32(), False),
            ("factor", FACTOR, False),
            ("factor_type", pa.string(), False),
            ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ]
    ),
    DatasetName.TRADING_STATUS: pa.schema(
        [
            ("instrument_id", pa.string(), False),
            ("exchange", pa.string(), False),
            ("asset_type", pa.string(), False),
            ("trade_date", pa.date32(), False),
            ("status", pa.string(), False),
            ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ]
    ),
    DatasetName.PRICE_LIMITS: pa.schema(
        [
            ("instrument_id", pa.string(), False),
            ("exchange", pa.string(), False),
            ("asset_type", pa.string(), False),
            ("trade_date", pa.date32(), False),
            ("upper_limit", PRICE, False),
            ("lower_limit", PRICE, False),
            ("rule_version", pa.string(), False),
            ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ]
    ),
    DatasetName.ADJUSTED_DAILY_BARS: pa.schema(
        [
            ("instrument_id", pa.string(), False),
            ("exchange", pa.string(), False),
            ("asset_type", pa.string(), False),
            ("trade_date", pa.date32(), False),
            ("open", LARGE_PRICE, False),
            ("high", LARGE_PRICE, False),
            ("low", LARGE_PRICE, False),
            ("close", LARGE_PRICE, False),
            ("adjustment_factor", FACTOR, False),
            ("adjustment_policy", pa.string(), False),
            ("source_data_version", pa.string(), False),
            ("factor_data_version", pa.string(), False),
        ]
    ),
    DatasetName.CORPORATE_ACTIONS: pa.schema(
        [
            ("instrument_id", pa.string(), False),
            ("exchange", pa.string(), False),
            ("asset_type", pa.string(), False),
            ("effective_date", pa.date32(), False),
            ("action_type", pa.string(), False),
            ("cash_per_share", PRICE, True),
            ("share_ratio", FACTOR, True),
            ("source", pa.string(), False),
            ("ingested_at_utc", UTC_TIMESTAMP, False),
        ]
    ),
}

SCHEMA_VERSIONS = {
    dataset: f"{dataset.value.replace('_', '-')}/1.0" for dataset in SCHEMAS
}


def schema_for(dataset: DatasetName) -> pa.Schema:
    """Return a canonical immutable Arrow schema."""

    return SCHEMAS[dataset]
