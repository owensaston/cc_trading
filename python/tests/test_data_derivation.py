from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pyarrow as pa

from quant.data.derivation import derive_adjusted_daily_bars
from quant.data.models import DatasetName
from quant.data.schemas import schema_for


def test_adjusted_bars_use_locked_canonical_multiplier() -> None:
    instrument_id = "018f0000-0000-7000-8000-000000000001"
    daily = pa.Table.from_pylist(
        [
            {
                "instrument_id": instrument_id,
                "exchange": "SSE",
                "asset_type": "equity",
                "trade_date": date(2024, 1, 2),
                "open": Decimal("10.0000"),
                "high": Decimal("11.0000"),
                "low": Decimal("9.0000"),
                "close": Decimal("10.5000"),
                "prev_close": Decimal("9.8000"),
                "volume": 100,
                "turnover": Decimal("1050.0000"),
                "source": "fixture",
                "source_revision": None,
                "ingested_at_utc": datetime(2024, 1, 3, tzinfo=UTC),
            }
        ],
        schema=schema_for(DatasetName.DAILY_BARS),
    )
    factors = pa.Table.from_pylist(
        [
            {
                "instrument_id": instrument_id,
                "exchange": "SSE",
                "effective_date": date(2024, 1, 3),
                "factor": Decimal("0.5000000000"),
                "factor_type": "qfq",
                "source": "fixture",
                "ingested_at_utc": datetime(2024, 1, 3, tzinfo=UTC),
            }
        ],
        schema=schema_for(DatasetName.ADJUSTMENT_FACTORS),
    )

    adjusted = derive_adjusted_daily_bars(
        daily,
        factors,
        adjustment_policy="qfq",
        source_data_version="daily-version",
        factor_data_version="factor-version",
    )

    assert adjusted.column("close")[0].as_py() == Decimal("5.2500")
    assert adjusted.column("adjustment_factor")[0].as_py() == Decimal("0.5000000000")
