"""Gold-layer deterministic derivations from locked Silver versions."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Literal

import pyarrow as pa

from quant.data.models import DatasetName
from quant.data.normalization import quantize_price
from quant.data.schemas import schema_for


def derive_adjusted_daily_bars(
    daily_bars: pa.Table,
    factors: pa.Table,
    *,
    adjustment_policy: Literal["qfq", "hfq"],
    source_data_version: str,
    factor_data_version: str,
) -> pa.Table:
    """Apply canonical multiplicative factors to real-price bars.

    Canonical factors always satisfy ``research_price = real_price * factor``.
    A sparse factor dated at a corporate-action boundary applies to earlier bars until
    the next boundary; dates after the newest boundary use the newest factor.
    """

    factor_rows: dict[str, list[tuple[date, Decimal]]] = defaultdict(list)
    for row in factors.to_pylist():
        if row["factor_type"] == adjustment_policy:
            factor_rows[str(row["instrument_id"])].append(
                (row["effective_date"], Decimal(row["factor"]))
            )
    for factor_series in factor_rows.values():
        factor_series.sort(key=lambda item: item[0])

    output: list[dict[str, object]] = []
    for row in daily_bars.to_pylist():
        instrument_id = str(row["instrument_id"])
        factor_values = factor_rows.get(instrument_id)
        if not factor_values:
            raise ValueError(f"Missing {adjustment_policy} factors for {instrument_id}.")
        trade_date = row["trade_date"]
        factor = next(
            (value for effective_date, value in factor_values if effective_date >= trade_date),
            factor_values[-1][1],
        )
        output.append(
            {
                "instrument_id": instrument_id,
                "exchange": row["exchange"],
                "asset_type": row["asset_type"],
                "trade_date": trade_date,
                "open": quantize_price(Decimal(row["open"]) * factor),
                "high": quantize_price(Decimal(row["high"]) * factor),
                "low": quantize_price(Decimal(row["low"]) * factor),
                "close": quantize_price(Decimal(row["close"]) * factor),
                "adjustment_factor": factor,
                "adjustment_policy": adjustment_policy,
                "source_data_version": source_data_version,
                "factor_data_version": factor_data_version,
            }
        )
    output.sort(key=lambda row: (str(row["instrument_id"]), str(row["trade_date"])))
    return pa.Table.from_pylist(output, schema=schema_for(DatasetName.ADJUSTED_DAILY_BARS))
