from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import SecretStr

from quant.data.models import (
    AssetType,
    Exchange,
    InstrumentRef,
    ProviderError,
    ProviderErrorCode,
)
from quant.data.providers import AkshareProvider, TushareProvider


class FakeFrame:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def to_dict(self, *, orient: str) -> list[dict[str, Any]]:
        assert orient == "records"
        return self.rows


class FakeAkshare:
    def stock_info_a_code_name(self) -> FakeFrame:
        return FakeFrame([{"code": "600000", "name": "浦发银行"}])

    def tool_trade_date_hist_sina(self) -> FakeFrame:
        return FakeFrame(
            [{"trade_date": date(2024, 1, 2)}, {"trade_date": date(2024, 1, 3)}]
        )

    def stock_zh_a_daily(self, **kwargs: str) -> FakeFrame:
        if kwargs.get("adjust") == "qfq-factor":
            return FakeFrame(
                [
                    {"date": date(1900, 1, 1), "qfq_factor": 1.0},
                    {"date": date(2024, 3, 1), "qfq_factor": 0.9},
                    {"date": date(2024, 6, 1), "qfq_factor": 0.8},
                ]
            )
        return FakeFrame(
            [
                {
                    "date": date(2024, 1, 2),
                    "open": 10.01,
                    "high": 10.30,
                    "low": 9.99,
                    "close": 10.20,
                    "volume": 1200,
                    "amount": 12240.0,
                },
                {
                    "date": date(2024, 1, 3),
                    "open": 10.21,
                    "high": 10.50,
                    "low": 10.10,
                    "close": 10.40,
                    "volume": 1300,
                    "amount": 13520.0,
                },
            ]
        )

    def fund_etf_hist_sina(self, **kwargs: str) -> FakeFrame:
        return FakeFrame(
            [
                {
                    "date": date(2024, 1, 1),
                    "open": 3.90,
                    "high": 3.95,
                    "low": 3.88,
                    "close": 3.92,
                    "volume": 5000,
                    "amount": 19600.0,
                },
                {
                    "date": date(2024, 1, 2),
                    "open": 3.92,
                    "high": 3.98,
                    "low": 3.90,
                    "close": 3.95,
                    "volume": 6000,
                    "amount": 23700.0,
                },
                {
                    "date": date(2024, 1, 3),
                    "open": 3.95,
                    "high": 4.00,
                    "low": 3.93,
                    "close": 3.97,
                    "volume": 7000,
                    "amount": 27790.0,
                },
            ]
        )


def test_requests_timeout_patch_is_applied_once() -> None:
    import requests

    from quant.data.providers.akshare import _patch_requests_timeout

    captured: list[float] = []
    original = requests.Session.request
    try:
        def recording(session: requests.Session, method: str, url: str, **kwargs: Any) -> None:
            captured.append(float(kwargs.get("timeout", -1)))

        requests.Session.request = recording  # type: ignore[assignment]
        _patch_requests_timeout(15.0)
        assert requests.Session.request.__name__ == "request_with_timeout"  # type: ignore[attr-defined]
        _patch_requests_timeout(30.0)
        assert requests.Session.request.__name__ == "request_with_timeout"  # type: ignore[attr-defined]
    finally:
        requests.Session.request = original  # type: ignore[assignment]


def test_akshare_maps_sina_shares_and_declares_actual_calendar_coverage() -> None:
    provider = AkshareProvider(FakeAkshare(), rate_limit_seconds=0)
    reference = InstrumentRef(
        local_code="600000", exchange=Exchange.SSE, asset_type=AssetType.EQUITY
    )

    instruments = provider.get_instruments()
    batch = provider.get_daily_bars([reference], date(2024, 1, 2), date(2024, 1, 3))
    calendar = provider.get_trade_calendar(
        Exchange.SSE, date(2024, 1, 2), date(2024, 1, 3)
    )

    assert instruments.records[0].local_code == "600000"
    assert instruments.warnings
    assert batch.records[0].volume == Decimal("1200")
    assert batch.records[0].volume_unit == "shares"
    assert batch.records[0].prev_close is None
    assert batch.records[1].prev_close == Decimal("10.20")
    assert batch.records[1].turnover == Decimal("13520.0")
    assert batch.request_parameters["volume_conversion"] == "shares-as-is"
    assert len(calendar.records) == 2
    assert provider.capabilities().require(calendar.dataset).max_date == date(2024, 1, 3)


def test_akshare_filters_etf_full_history_to_requested_window() -> None:
    provider = AkshareProvider(FakeAkshare(), rate_limit_seconds=0)
    reference = InstrumentRef(
        local_code="510300", exchange=Exchange.SSE, asset_type=AssetType.ETF
    )

    batch = provider.get_daily_bars([reference], date(2024, 1, 2), date(2024, 1, 3))

    assert [item.trade_date for item in batch.records] == [date(2024, 1, 2), date(2024, 1, 3)]
    assert batch.records[0].prev_close == Decimal("3.92")
    assert batch.records[1].volume == Decimal("7000")
    assert batch.records[1].volume_unit == "shares"


def test_akshare_filters_baseline_factor_row_outside_window() -> None:
    provider = AkshareProvider(FakeAkshare(), rate_limit_seconds=0, factor_rate_limit_seconds=0)
    reference = InstrumentRef(
        local_code="600000", exchange=Exchange.SSE, asset_type=AssetType.EQUITY
    )

    batch = provider.get_adjustment_factors(
        [reference], date(2024, 1, 1), date(2024, 12, 31), factor_type="qfq"
    )

    assert [item.effective_date for item in batch.records] == [
        date(2024, 3, 1), date(2024, 6, 1),
    ]
    assert batch.records[0].factor == Decimal("1") / Decimal("0.9")


def test_akshare_rejects_calendar_dates_not_returned_by_source() -> None:
    provider = AkshareProvider(FakeAkshare())

    with pytest.raises(ProviderError) as captured:
        provider.get_trade_calendar(
            Exchange.SSE, date(2024, 1, 2), date(2024, 1, 4)
        )

    assert captured.value.code == ProviderErrorCode.UNSUPPORTED_COVERAGE


def test_tushare_without_token_is_disabled_and_does_not_leak_token() -> None:
    disabled = TushareProvider()
    enabled = TushareProvider(SecretStr("rotated-secret"))

    assert not disabled.capabilities().enabled
    assert enabled.capabilities().enabled
    assert "rotated-secret" not in repr(enabled.capabilities())
    with pytest.raises(ProviderError) as captured:
        disabled.get_instruments()
    assert captured.value.code == ProviderErrorCode.AUTHENTICATION_REQUIRED
