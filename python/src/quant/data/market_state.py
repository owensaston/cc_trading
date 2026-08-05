"""Gold-layer market-state derivations: price limits and suspension status.

These derivations turn locked Silver daily bars, instruments and calendars into
the `price_limits` and `trading_status` datasets without a dedicated provider.
Rule versions make the derivation auditable: `cn-2024-v1` applies the A-share
limit table (main-board +/-10% with ST +/-5%, ChiNext/STAR +/-20%, BSE +/-30%,
ETF +/-10%) rounded to the 0.01 CNY tick, and marks every covered trading day
inside the listing window without a bar as suspended. Absence of a bar is only
treated as suspension inside the listing window on a locked trading calendar —
never outside it.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

import pyarrow as pa

from quant.data.models import DatasetName
from quant.data.normalization import quantize_factor
from quant.data.schemas import schema_for

RULE_CN_2024_V1 = "cn-2024-v1"
CENT = Decimal("0.01")

_MARKET_STATE_SOURCE = "rule-derivation"


def limit_ratio(local_code: str, asset_type: str, is_st: bool) -> Decimal:
    """Return the one-sided price-limit ratio for A-share rule cn-2024-v1."""
    if asset_type == "etf":
        return Decimal("0.10")
    prefix = local_code[:3]
    if prefix in {"300", "301", "688", "689"}:
        return Decimal("0.20")
    if local_code.startswith(("4", "8")) or local_code.startswith("92"):
        return Decimal("0.30")
    return Decimal("0.05") if is_st else Decimal("0.10")


def derive_price_limits(
    daily_bars: pa.Table,
    instruments: pa.Table,
    *,
    rule_version: str = RULE_CN_2024_V1,
) -> pa.Table:
    """Compute upper/lower limit prices from previous closes per rule version.

    Bars without a previous close (window edges) are skipped: their limit
    prices are unknowable from the locked window.
    """

    instrument_rules: dict[str, tuple[str, Decimal]] = {}
    for row in instruments.to_pylist():
        instrument_rules[str(row["instrument_id"])] = (
            str(row["local_code"]),
            limit_ratio(str(row["local_code"]), str(row["asset_type"]), bool(row["is_st"])),
        )

    rows: list[dict[str, object]] = []
    for row in daily_bars.to_pylist():
        instrument_id = str(row["instrument_id"])
        rules = instrument_rules.get(instrument_id)
        previous = row.get("prev_close")
        if rules is None or previous is None:
            continue
        _, ratio = rules
        base = Decimal(previous)
        upper = (base * (Decimal(1) + ratio)).quantize(CENT, rounding=ROUND_HALF_UP)
        lower = (base * (Decimal(1) - ratio)).quantize(CENT, rounding=ROUND_HALF_UP)
        rows.append({
            "instrument_id": instrument_id, "exchange": str(row["exchange"]),
            "asset_type": str(row["asset_type"]), "trade_date": row["trade_date"],
            "upper_limit": upper, "lower_limit": lower, "rule_version": rule_version,
            "source": _MARKET_STATE_SOURCE, "ingested_at_utc": datetime.now(UTC),
        })
    rows.sort(key=lambda item: (str(item["instrument_id"]), str(item["trade_date"])))
    return pa.Table.from_pylist(rows, schema=schema_for(DatasetName.PRICE_LIMITS))


def derive_trading_status(
    daily_bars: pa.Table,
    instruments: pa.Table,
    trade_calendar: pa.Table,
    *,
    as_of_date: date | None = None,
) -> pa.Table:
    """Derive per-instrument trading status from bar presence.

    A bar present on a locked trading day inside the listing window means
    `trading`; a covered trading day without a bar means `suspended`. Days
    outside the listing window (pre-listing, delisted) are not emitted.
    """

    listing: dict[str, tuple[date | None, date | None]] = {}
    for row in instruments.to_pylist():
        listing[str(row["instrument_id"])] = (row.get("listed_date"), row.get("delisted_date"))

    daily_rows = daily_bars.to_pylist()
    bars_by_instrument: dict[str, list[dict[str, Any]]] = defaultdict(list)
    present: set[tuple[str, date]] = set()
    for row in daily_rows:
        bars_by_instrument[str(row["instrument_id"])].append(row)
        present.add((str(row["instrument_id"]), row["trade_date"]))

    calendar_by_exchange: dict[str, list[date]] = {}
    for row in trade_calendar.to_pylist():
        if row["is_open"]:
            calendar_by_exchange.setdefault(str(row["exchange"]), []).append(row["trade_date"])

    rows: list[dict[str, object]] = []
    for instrument_id, (listed, delisted) in listing.items():
        bar_rows = bars_by_instrument.get(instrument_id)
        if not bar_rows:
            continue
        asset_type = str(bar_rows[0]["asset_type"])
        exchanges = {str(row["exchange"]) for row in bar_rows}
        for exchange in exchanges:
            for trade_date in calendar_by_exchange.get(exchange, []):
                if listed is not None and trade_date < listed:
                    continue
                if delisted is not None and trade_date > delisted:
                    continue
                if as_of_date is not None and trade_date > as_of_date:
                    continue
                status = "trading" if (instrument_id, trade_date) in present else "suspended"
                rows.append({
                    "instrument_id": instrument_id, "exchange": exchange,
                    "asset_type": asset_type,
                    "trade_date": trade_date, "status": status,
                    "source": _MARKET_STATE_SOURCE, "ingested_at_utc": datetime.now(UTC),
                })
    rows.sort(key=lambda item: (str(item["instrument_id"]), str(item["trade_date"])))
    return pa.Table.from_pylist(rows, schema=schema_for(DatasetName.TRADING_STATUS))


def infer_adjustment_factors(
    real_bars: pa.Table,
    adjusted_bars: pa.Table,
    *,
    factor_type: Literal["qfq", "hfq"],
) -> pa.Table:
    """Infer canonical factors from real and adjusted close pairs.

    ``research_price = real_price * factor`` holds for every trading day of a
    fixed-adjustment series, so the last common close ratio is the canonical
    factor for the whole window. Only instruments covered by both inputs are
    emitted.
    """

    real_close: dict[str, dict[date, Decimal]] = {}
    for row in real_bars.to_pylist():
        real_close.setdefault(str(row["instrument_id"]), {})[row["trade_date"]] = Decimal(
            row["close"]
        )
    adjusted_close: dict[str, dict[date, Decimal]] = {}
    for row in adjusted_bars.to_pylist():
        adjusted_close.setdefault(str(row["instrument_id"]), {})[row["trade_date"]] = Decimal(
            row["close"]
        )

    rows: list[dict[str, object]] = []
    for instrument_id, real_by_date in real_close.items():
        adjusted_by_date = adjusted_close.get(instrument_id)
        if not adjusted_by_date:
            continue
        common = sorted(set(real_by_date) & set(adjusted_by_date))
        if not common:
            continue
        last_date = common[-1]
        factor = quantize_factor(adjusted_by_date[last_date] / real_by_date[last_date])
        rows.append({
            "instrument_id": instrument_id,
            "exchange": next(
                (str(row["exchange"]) for row in real_bars.to_pylist()
                 if str(row["instrument_id"]) == instrument_id), ""
            ),
            "effective_date": last_date,
            "factor": factor,
            "factor_type": factor_type,
            "source": "rule-derivation:tencent-adjusted",
            "ingested_at_utc": datetime.now(UTC),
        })
    rows.sort(key=lambda item: (str(item["instrument_id"]), str(item["effective_date"])))
    return pa.Table.from_pylist(rows, schema=schema_for(DatasetName.ADJUSTMENT_FACTORS))
