"""Deterministic data-quality gates executed before publication."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

import pyarrow as pa

from quant.data.models import (
    DatasetName,
    QualityFinding,
    QualityReport,
    QualitySeverity,
)
from quant.data.schemas import schema_for

PRIMARY_KEYS: dict[DatasetName, tuple[str, ...]] = {
    DatasetName.INSTRUMENTS: ("instrument_id",),
    DatasetName.TRADE_CALENDAR: ("exchange", "trade_date"),
    DatasetName.DAILY_BARS: ("instrument_id", "trade_date"),
    DatasetName.ADJUSTMENT_FACTORS: ("instrument_id", "effective_date"),
    DatasetName.TRADING_STATUS: ("instrument_id", "trade_date"),
    DatasetName.PRICE_LIMITS: ("instrument_id", "trade_date"),
    DatasetName.ADJUSTED_DAILY_BARS: ("instrument_id", "trade_date"),
    DatasetName.CORPORATE_ACTIONS: ("instrument_id", "effective_date", "action_type"),
}


def validate_table(
    dataset: DatasetName,
    table: pa.Table,
    fingerprint: str,
    *,
    known_trade_dates: set[Any] | None = None,
    previous_row_count: int | None = None,
    warning_drop_ratio: float = 0.05,
    error_drop_ratio: float = 0.20,
    instrument_validity: dict[str, tuple[Any | None, Any | None]] | None = None,
) -> QualityReport:
    findings: list[QualityFinding] = []
    rows = table.to_pylist()
    if not table.schema.equals(schema_for(dataset), check_metadata=False):
        findings.append(
            QualityFinding(
                rule="canonical_schema",
                severity=QualitySeverity.FATAL,
                message="Arrow schema does not exactly match the canonical contract.",
            )
        )
    if not rows:
        findings.append(
            QualityFinding(
                rule="non_empty_dataset",
                severity=QualitySeverity.ERROR,
                message="A collected dataset must contain at least one row.",
            )
        )
    _check_duplicate_keys(dataset, rows, findings)
    if dataset in {DatasetName.DAILY_BARS, DatasetName.ADJUSTED_DAILY_BARS}:
        _check_daily_bars(rows, findings, known_trade_dates)
    if dataset == DatasetName.ADJUSTMENT_FACTORS:
        for row in rows:
            if Decimal(row["factor"]) <= 0:
                findings.append(
                    QualityFinding(
                        rule="positive_adjustment_factor",
                        severity=QualitySeverity.ERROR,
                        message="Adjustment factor must be positive.",
                        row_key=f"{row['instrument_id']}:{row['effective_date']}",
                    )
                )
    if dataset == DatasetName.TRADING_STATUS:
        _check_trading_status(rows, findings)
    if dataset == DatasetName.PRICE_LIMITS:
        _check_price_limits(rows, findings)
    if dataset == DatasetName.CORPORATE_ACTIONS:
        _check_corporate_actions(rows, findings)
    if instrument_validity is not None:
        _check_instrument_validity(rows, findings, instrument_validity)
    _check_coverage(
        len(rows),
        previous_row_count,
        warning_drop_ratio,
        error_drop_ratio,
        findings,
    )
    publishable = not any(
        item.severity in {QualitySeverity.ERROR, QualitySeverity.FATAL} for item in findings
    )
    return QualityReport(
        result="passed" if publishable else "failed",
        findings=tuple(findings),
        row_count=len(rows),
        content_fingerprint=fingerprint,
    )


def _check_duplicate_keys(
    dataset: DatasetName,
    rows: list[dict[str, Any]],
    findings: list[QualityFinding],
) -> None:
    fields = PRIMARY_KEYS[dataset]
    seen: set[tuple[Any, ...]] = set()
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in seen:
            findings.append(
                QualityFinding(
                    rule="unique_primary_key",
                    severity=QualitySeverity.ERROR,
                    message="Duplicate primary key.",
                    row_key=":".join(str(item) for item in key),
                )
            )
        seen.add(key)


def _check_daily_bars(
    rows: list[dict[str, Any]],
    findings: list[QualityFinding],
    known_trade_dates: set[Any] | None,
) -> None:
    for row in rows:
        key = f"{row['instrument_id']}:{row['trade_date']}"
        values = [Decimal(row[name]) for name in ("open", "high", "low", "close")]
        open_price, high, low, close = values
        # Gold adjusted bars carry no turnover/volume columns; skip when absent.
        turnover = Decimal(row["turnover"]) if "turnover" in row else Decimal(0)
        volume = int(row["volume"]) if "volume" in row else 0
        if min(values) <= 0 or turnover < 0 or volume < 0:
            findings.append(
                QualityFinding(
                    rule="non_negative_market_values",
                    severity=QualitySeverity.ERROR,
                    message="Prices must be positive; volume and turnover must be non-negative.",
                    row_key=key,
                )
            )
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            findings.append(
                QualityFinding(
                    rule="ohlc_relationship",
                    severity=QualitySeverity.ERROR,
                    message="OHLC relationship is invalid.",
                    row_key=key,
                )
            )
        if known_trade_dates is not None and row["trade_date"] not in known_trade_dates:
            findings.append(
                QualityFinding(
                    rule="known_trade_date",
                    severity=QualitySeverity.ERROR,
                    message="Bar date is absent from the locked trade calendar.",
                    row_key=key,
                )
            )


def _check_trading_status(
    rows: list[dict[str, Any]], findings: list[QualityFinding]
) -> None:
    for row in rows:
        if row["status"] not in {"trading", "suspended", "unknown"}:
            findings.append(
                QualityFinding(
                    rule="trading_status_enum",
                    severity=QualitySeverity.ERROR,
                    message="Trading status is not recognized.",
                    row_key=f"{row['instrument_id']}:{row['trade_date']}",
                )
            )


def _check_price_limits(
    rows: list[dict[str, Any]], findings: list[QualityFinding]
) -> None:
    for row in rows:
        upper = Decimal(row["upper_limit"])
        lower = Decimal(row["lower_limit"])
        if lower <= 0 or upper <= 0 or lower > upper:
            findings.append(
                QualityFinding(
                    rule="price_limit_bounds",
                    severity=QualitySeverity.ERROR,
                    message="Price limits must be positive and lower <= upper.",
                    row_key=f"{row['instrument_id']}:{row['trade_date']}",
                )
            )


def _check_corporate_actions(
    rows: list[dict[str, Any]], findings: list[QualityFinding]
) -> None:
    for row in rows:
        action_type = row["action_type"]
        valid = (
            action_type == "cash_dividend"
            and row["cash_per_share"] is not None
            and Decimal(row["cash_per_share"]) >= 0
        ) or (
            action_type == "share_ratio"
            and row["share_ratio"] is not None
            and Decimal(row["share_ratio"]) > 0
        )
        if not valid:
            findings.append(
                QualityFinding(
                    rule="corporate_action_payload",
                    severity=QualitySeverity.ERROR,
                    message="Corporate-action payload does not match its type.",
                    row_key=f"{row['instrument_id']}:{row['effective_date']}",
                )
            )


def _check_instrument_validity(
    rows: list[dict[str, Any]],
    findings: list[QualityFinding],
    validity: dict[str, tuple[Any | None, Any | None]],
) -> None:
    for row in rows:
        instrument_id = row.get("instrument_id")
        value = row.get("trade_date") or row.get("effective_date")
        if instrument_id is None or value is None:
            continue
        window = validity.get(str(instrument_id))
        if window is None:
            findings.append(
                QualityFinding(
                    rule="known_instrument",
                    severity=QualitySeverity.ERROR,
                    message="Instrument is not present in locked master data.",
                    row_key=f"{instrument_id}:{value}",
                )
            )
            continue
        listed, delisted = window
        if (listed is not None and value < listed) or (delisted is not None and value > delisted):
            findings.append(
                QualityFinding(
                    rule="instrument_effective_window",
                    severity=QualitySeverity.ERROR,
                    message="Record is outside the instrument listing interval.",
                    row_key=f"{instrument_id}:{value}",
                )
            )


def _check_coverage(
    row_count: int,
    previous_row_count: int | None,
    warning_ratio: float,
    error_ratio: float,
    findings: list[QualityFinding],
) -> None:
    if previous_row_count is None or previous_row_count == 0 or row_count >= previous_row_count:
        return
    drop = (previous_row_count - row_count) / previous_row_count
    if drop >= error_ratio:
        severity = QualitySeverity.ERROR
    elif drop >= warning_ratio:
        severity = QualitySeverity.WARNING
    else:
        return
    findings.append(
        QualityFinding(
            rule="coverage_row_count_drop",
            severity=severity,
            message=f"Row count dropped by {drop:.2%} from the previous version.",
        )
    )


def has_fatal(findings: Iterable[QualityFinding]) -> bool:
    return any(item.severity == QualitySeverity.FATAL for item in findings)
