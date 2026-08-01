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

    def stock_zh_a_hist(self, **_: str) -> FakeFrame:
        return FakeFrame(
            [
                {
                    "日期": date(2024, 1, 2),
                    "开盘": 10.01,
                    "最高": 10.30,
                    "最低": 9.99,
                    "收盘": 10.20,
                    "成交量": 12,
                    "成交额": 12240.0,
                    "涨跌额": 0.20,
                }
            ]
        )


def test_akshare_maps_lots_and_declares_actual_calendar_coverage() -> None:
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
    assert batch.records[0].volume == Decimal("12")
    assert batch.records[0].volume_unit == "lots"
    assert batch.request_parameters["volume_conversion"] == "lots*100=shares"
    assert len(calendar.records) == 2
    assert provider.capabilities().require(calendar.dataset).max_date == date(2024, 1, 3)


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
