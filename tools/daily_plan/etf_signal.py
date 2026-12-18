"""Independent 10k ETF shadow target planner; never places orders."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

D = Decimal
ZERO = D(0)
ONE = D(1)
LOT_WEIGHT = D("0.25")
MAX_VOLATILITY = D("0.25")
STRATEGY = "etf-trend-shadow-v1"


@dataclass(frozen=True)
class Bar:
    day: date
    close: Decimal
    turnover: Decimal


def decimal(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("decimal string required")
    result = D(value)
    if not result.is_finite() or result < ZERO:
        raise ValueError("invalid decimal")
    return result


def calculate(
    sessions: Sequence[date],
    series: Mapping[str, Sequence[Bar]],
    positions: Mapping[str, Decimal],
    equity: Decimal,
    peak: Decimal,
) -> dict[str, Any]:
    """Produce absolute target allocations using only common, completed sessions."""
    if len(sessions) < 61 or list(sessions) != sorted(set(sessions)):
        raise ValueError("61 distinct ordered trading sessions required")
    if not series or not set(positions) <= set(series):
        raise ValueError("incomplete universe or existing holding")
    if not equity.is_finite() or not peak.is_finite() or not ZERO < equity <= peak:
        raise ValueError("invalid account equity/peak")
    if any(not w.is_finite() or not ZERO <= w <= ONE for w in positions.values()):
        raise ValueError("invalid position weight")
    if sum(positions.values(), ZERO) > ONE:
        raise ValueError("account is not long-only unleveraged")

    required = list(sessions[-61:])
    metrics: dict[str, Any] = {}
    scores: dict[str, Decimal] = {}
    for instrument, bars in sorted(series.items()):
        if len({bar.day for bar in bars}) != len(bars):
            raise ValueError(f"{instrument}: duplicate bars")
        if any(bar.day > required[-1] for bar in bars):
            raise ValueError(f"{instrument}: future bar")
        by_day = {bar.day: bar for bar in bars}
        if any(day not in by_day for day in required):
            raise ValueError(f"{instrument}: incomplete or stale trading window")
        rows = [by_day[day] for day in required]
        if any(
            not b.close.is_finite() or b.close <= ZERO
            or not b.turnover.is_finite() or b.turnover < ZERO
            for b in rows
        ):
            raise ValueError(f"{instrument}: invalid price or turnover")
        prices = [row.close for row in rows]
        returns = [b / a - ONE for a, b in zip(prices[:-1], prices[1:], strict=True)]
        mean = sum(returns, ZERO) / D(60)
        vol = (sum(((r - mean) ** 2 for r in returns), ZERO) / D(59) * D(252)).sqrt()
        momentum = prices[-1] / prices[0] - ONE
        ma = sum(prices[-60:], ZERO) / D(60)
        amount = sum((row.turnover for row in rows[-20:]), ZERO) / D(20)
        eligible = momentum > ZERO and prices[-1] > ma and vol <= MAX_VOLATILITY
        eligible = eligible and amount >= D("20000000")
        metrics[instrument] = {
            "momentum_60": str(momentum), "annualized_volatility_60": str(vol),
            "average_turnover_20": str(amount), "eligible": eligible,
        }
        if eligible:
            scores[instrument] = momentum

    ranked = sorted(scores, key=lambda i: (-scores[i], i))
    drawdown = ONE - equity / peak
    # No new allocation during a drawdown event; shrink existing exposure only.
    if drawdown >= D("0.05"):
        ceiling = ZERO if drawdown >= D("0.10") else LOT_WEIGHT
        total = sum(positions.values(), ZERO)
        scale = min(ONE, ceiling / total) if total else ZERO
        goals = {i: min(positions.get(i, ZERO) * scale, LOT_WEIGHT) for i in series}
        reason = "drawdown_reduce_only"
    else:
        selected = set(ranked[:2])
        goals = {i: LOT_WEIGHT if i in selected else ZERO for i in series}
        reason = "trend_rank"
    targets = []
    for instrument, goal in sorted(goals.items()):
        current = positions.get(instrument, ZERO)
        delta = goal - current
        targets.append({
            "instrument_id": instrument,
            "action": "INCREASE" if delta > ZERO else "REDUCE" if delta < ZERO else "HOLD",
            "current_weight": str(current), "target_weight": str(goal),
            "delta_weight": str(delta), "indicative_target_value_cny": str(
                (equity * goal).quantize(D("0.01"))
            ),
            **metrics[instrument],
        })
    return {
        "status": "RESEARCH_TARGETS", "reason": reason,
        "as_of": str(required[-1]), "ranked": ranked,
        "drawdown": str(drawdown), "targets": targets,
        "target_cash_weight": str(ONE - sum(goals.values(), ZERO)),
        "not_orders": True, "can_auto_execute": False,
    }


def from_snapshot(
    snapshot_id: str, as_of: date, instruments: Sequence[str], account: dict[str, Any]
) -> dict[str, Any]:
    # Lazy imports allow the pure calculator to be independently unit-tested.
    from quant.config import get_settings
    from quant.data.metadata import SqlAlchemyMetadataRepository
    from quant.data.models import DatasetName
    from quant.data.snapshot_reader import SnapshotMarketReader

    if not instruments or len(set(instruments)) != len(instruments):
        raise ValueError("provide a fixed unique ETF universe")
    if account["mode"] != "SHADOW" or account["session"] != str(as_of):
        raise ValueError("shadow account must match the signal session")
    if account["initial_capital"] != "10000" or not account["account_version"]:
        raise ValueError("expected separate versioned 10000 CNY shadow account")
    positions = {key: decimal(value) for key, value in account["positions"].items()}
    if sum(positions.values(), ZERO) + decimal(account["cash_weight"]) != ONE:
        raise ValueError("account weights do not reconcile")
    settings = get_settings()
    repository = SqlAlchemyMetadataRepository(settings.database_url)
    manifest = repository.get_snapshot(snapshot_id)
    if manifest is None or manifest.end_date != as_of:
        raise ValueError("no registered snapshot ending on the requested session")
    reader = SnapshotMarketReader(settings.local_data_root, manifest)
    reader.verify_snapshot()
    # Reject sources explicitly marked as fixture/engineering. This does not
    # prove authenticity; the operator must verify the provider provenance.
    for member in manifest.members:
        metadata = repository.get(member.data_version)
        if metadata is None or metadata.status != "published":
            raise ValueError("unregistered or unpublished dataset member")
        if any(
            marker in str(source).lower()
            for source in metadata.source
            for marker in ("fixture", "engineering", "synthetic")
        ):
            raise ValueError("engineering dataset cannot create market research targets")

    table = reader._dataset_table(  # use the existing hash-verifying reader
        DatasetName.TRADE_CALENDAR, ["exchange", "trade_date", "is_open"],
        manifest.start_date, as_of,
    )
    calendar = table.to_pylist()
    series: dict[str, list[Bar]] = {}
    common_sessions: list[date] | None = None
    availability: dict[str, str] = {}
    for instrument in instruments:
        meta = reader.instrument(instrument)
        if meta is None or meta["asset_type"] != "etf":
            raise ValueError(f"{instrument}: not a registered ETF")
        sessions = sorted({
            row["trade_date"] for row in calendar
            if row["exchange"] == meta["exchange"] and row["is_open"]
            and manifest.start_date <= row["trade_date"] <= as_of
        })[-61:]
        if len(sessions) != 61 or sessions[-1] != as_of:
            raise ValueError("calendar does not confirm 61 sessions ending on as-of")
        if common_sessions is None:
            common_sessions = sessions
        elif sessions != common_sessions:
            raise ValueError("ETF calendars do not agree")
        rows = reader.bars(instrument, sessions[0], as_of, "qfq")
        series[instrument] = [
            Bar(date.fromisoformat(row["trade_date"]), decimal(row["close"]),
                decimal(row["turnover"]))
            for row in rows
        ]
        availability[instrument] = rows[-1]["trading_status"] if rows else "unknown"
    assert common_sessions is not None
    return calculate(
        common_sessions, series, positions, decimal(account["equity"]), decimal(account["peak"])
    ) | {
        "snapshot_id": snapshot_id, "account_version": account["account_version"],
        "closing_status": availability,
        "survivorship_bias_status": manifest.survivorship_bias_status,
        "adjustment_policy": "qfq", "universe": sorted(instruments),
        "execution_status": "UNVERIFIED_NEXT_SESSION",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-id", required=True)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--instrument-id", action="append", required=True)
    parser.add_argument("--account", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    account_hash = None
    try:
        raw = args.account.read_bytes()
        account_hash = hashlib.sha256(raw).hexdigest()
        report = from_snapshot(args.snapshot_id, args.as_of, args.instrument_id, json.loads(raw))
    except Exception as exc:
        # Fail closed; never expose DB credentials or provider exception text.
        report = {"status": "BLOCKED", "reason": type(exc).__name__}
        if type(exc) is ValueError and len(str(exc)) <= 200:
            report["reason"] = str(exc)
    report |= {
        "mode": "SHADOW", "strategy": STRATEGY,
        "as_of": str(args.as_of), "requested_snapshot_id": args.snapshot_id,
        "account_sha256": account_hash, "not_orders": True, "can_auto_execute": False,
        "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as f:
        temporary = Path(f.name)
        json.dump(report, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    try:
        os.replace(temporary, args.output)
    finally:
        temporary.unlink(missing_ok=True)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report["status"] == "BLOCKED")


if __name__ == "__main__":
    raise SystemExit(main())
