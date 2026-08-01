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

PRIMARY_KEYS: dict[DatasetName, tuple[str, ...]] = {
    DatasetName.INSTRUMENTS: ("instrument_id",),
    DatasetName.TRADE_CALENDAR: ("exchange", "trade_date"),
    DatasetName.DAILY_BARS: ("instrument_id", "trade_date"),
    DatasetName.ADJUSTMENT_FACTORS: ("instrument_id", "effective_date"),
    DatasetName.TRADING_STATUS: ("instrument_id", "trade_date"),
    DatasetName.PRICE_LIMITS: ("instrument_id", "trade_date"),
    DatasetName.ADJUSTED_DAILY_BARS: ("instrument_id", "trade_date"),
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
) -> QualityReport:
    findings: list[QualityFinding] = []
    rows = table.to_pylist()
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
        if min(values) < 0 or Decimal(row["turnover"]) < 0 or int(row["volume"]) < 0:
            findings.append(
                QualityFinding(
                    rule="non_negative_market_values",
                    severity=QualitySeverity.ERROR,
                    message="Price, volume and turnover must be non-negative.",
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
