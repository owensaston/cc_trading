"""Build chart-ready strategy trade points from immutable experiment artifacts."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel


class TradePoint(BaseModel):
    instrument_id: str
    event_type: Literal["signal", "execution", "rejection"]
    event_date: str
    signal_date: str | None
    execution_date: str | None
    side: Literal["buy", "sell"] | None
    action: Literal["open", "add", "reduce", "close", "buy", "sell", "unknown"]
    price: str | None
    quantity: int | None
    order_id: str | None
    fill_id: str | None
    order_status: str | None
    rejection_code: str | None
    position_before: str | None
    position_after: str | None


class TradePointInstrument(BaseModel):
    instrument_id: str
    point_count: int
    first_date: str
    last_date: str


class TradePointsResponse(BaseModel):
    experiment_id: str
    data_snapshot_id: str
    total: int
    instruments: list[TradePointInstrument]
    items: list[TradePoint]


def _date_text(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if value is None or value == "":
        return None
    return str(value)


def _quantity(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _side(value: Any) -> str | None:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in {"buy", "sell"} else None


def _initial_positions(request: dict[str, Any]) -> dict[str, int]:
    raw_positions = request.get("initial_positions", {})
    if not isinstance(raw_positions, dict):
        return {}
    positions: dict[str, int] = {}
    for instrument_id, raw_position in raw_positions.items():
        if not isinstance(raw_position, dict):
            continue
        quantity = _quantity(raw_position.get("total"))
        if quantity is not None and quantity >= 0:
            positions[str(instrument_id)] = quantity
    return positions


def _action(side: str | None, before: int | None, after: int | None) -> str:
    if side not in {"buy", "sell"}:
        return "unknown"
    if before is None or after is None:
        return side
    if side == "buy":
        return "open" if before == 0 and after > 0 else "add"
    if before > 0 and after == 0:
        return "close"
    if after >= 0 and before > after:
        return "reduce"
    return "unknown"


def _base_point(
    *,
    instrument_id: str,
    event_type: str,
    event_date: str,
    signal_date: str | None,
    execution_date: str | None,
    side: str | None,
    action: str,
    price: Any,
    quantity: int | None,
    order_id: str | None,
    fill_id: str | None,
    order_status: str | None,
    rejection_code: str | None,
    position_before: int | None = None,
    position_after: int | None = None,
) -> dict[str, Any]:
    return {
        "instrument_id": instrument_id,
        "event_type": event_type,
        "event_date": event_date,
        "signal_date": signal_date,
        "execution_date": execution_date,
        "side": side,
        "action": action,
        "price": None if price is None else str(price),
        "quantity": quantity,
        "order_id": order_id,
        "fill_id": fill_id,
        "order_status": order_status,
        "rejection_code": rejection_code,
        "position_before": None if position_before is None else str(position_before),
        "position_after": None if position_after is None else str(position_after),
    }


def build_trade_points(
    *,
    experiment_id: str,
    data_snapshot_id: str,
    request: dict[str, Any],
    orders: list[dict[str, Any]],
    fills: list[dict[str, Any]],
    rejections: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return deterministic signal, execution and rejection points."""

    points: list[dict[str, Any]] = []
    orders_by_id: dict[str, dict[str, Any]] = {}
    for order in orders:
        order_id = str(order.get("order_id", ""))
        if order_id:
            orders_by_id[order_id] = order
        instrument_id = str(order.get("instrument_id", ""))
        event_date = _date_text(order.get("created_date"))
        if not instrument_id or event_date is None:
            continue
        side = _side(order.get("side"))
        points.append(
            _base_point(
                instrument_id=instrument_id,
                event_type="signal",
                event_date=event_date,
                signal_date=event_date,
                execution_date=None,
                side=side,
                action=side or "unknown",
                price=None,
                quantity=_quantity(order.get("quantity")),
                order_id=order_id or None,
                fill_id=None,
                order_status=str(order.get("status")) if order.get("status") else None,
                rejection_code=(
                    str(order.get("terminal_code")) if order.get("terminal_code") else None
                ),
            )
        )

    positions = _initial_positions(request)
    fill_indices: dict[str, int] = {}
    indexed_fills = list(enumerate(fills))
    indexed_fills.sort(key=lambda item: (_date_text(item[1].get("trade_date")) or "", item[0]))
    for _, fill in indexed_fills:
        instrument_id = str(fill.get("instrument_id", ""))
        event_date = _date_text(fill.get("trade_date"))
        if not instrument_id or event_date is None:
            continue
        side = _side(fill.get("side"))
        quantity = _quantity(fill.get("quantity"))
        before = positions.get(instrument_id, 0)
        after: int | None = None
        if quantity is not None and quantity >= 0 and side == "buy":
            after = before + quantity
        elif quantity is not None and quantity >= 0 and side == "sell" and quantity <= before:
            after = before - quantity
        action = _action(side, before, after)
        if after is not None:
            positions[instrument_id] = after
        fill_order_id = str(fill.get("order_id", "")) or None
        fill_index = fill_indices.get(fill_order_id or "", 0)
        fill_indices[fill_order_id or ""] = fill_index + 1
        order = orders_by_id.get(fill_order_id or "", {})
        signal_date = _date_text(order.get("created_date"))
        points.append(
            _base_point(
                instrument_id=instrument_id,
                event_type="execution",
                event_date=event_date,
                signal_date=signal_date,
                execution_date=event_date,
                side=side,
                action=action,
                price=fill.get("price"),
                quantity=quantity,
                order_id=fill_order_id,
                fill_id=f"{fill_order_id}:fill:{fill_index}" if fill_order_id else None,
                order_status=str(order.get("status")) if order.get("status") else "filled",
                rejection_code=None,
                position_before=before,
                position_after=after,
            )
        )

    for rejection in rejections:
        order_id = str(rejection.get("order_id", ""))
        order = orders_by_id.get(order_id, {})
        instrument_id = str(order.get("instrument_id", ""))
        event_date = _date_text(rejection.get("trade_date"))
        if not instrument_id or event_date is None:
            continue
        signal_date = _date_text(order.get("created_date"))
        points.append(
            _base_point(
                instrument_id=instrument_id,
                event_type="rejection",
                event_date=event_date,
                signal_date=signal_date,
                execution_date=None,
                side=_side(order.get("side")),
                action=_side(order.get("side")) or "unknown",
                price=None,
                quantity=_quantity(order.get("quantity")),
                order_id=order_id or None,
                fill_id=None,
                order_status=str(order.get("status")) if order.get("status") else "rejected",
                rejection_code=str(rejection.get("code")) if rejection.get("code") else None,
            )
        )

    event_rank = {"signal": 0, "execution": 1, "rejection": 2}
    points.sort(
        key=lambda point: (
            point["event_date"],
            event_rank.get(point["event_type"], 9),
            point["instrument_id"],
            point["order_id"] or "",
            point["fill_id"] or "",
        )
    )
    summaries: list[dict[str, Any]] = []
    for instrument_id in sorted({point["instrument_id"] for point in points}):
        instrument_points = [
            point for point in points if point["instrument_id"] == instrument_id
        ]
        dates = [point["event_date"] for point in instrument_points]
        summaries.append(
            {
                "instrument_id": instrument_id,
                "point_count": len(instrument_points),
                "first_date": min(dates),
                "last_date": max(dates),
            }
        )
    return {
        "experiment_id": experiment_id,
        "data_snapshot_id": data_snapshot_id,
        "total": len(points),
        "instruments": summaries,
        "items": points,
    }
