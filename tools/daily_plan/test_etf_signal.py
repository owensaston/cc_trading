"""Engineering tests only; synthetic price paths are not market evidence."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import TestCase

from etf_signal import Bar, calculate


class EtfSignalTest(TestCase):
    def setUp(self) -> None:
        self.sessions = [date(2026, 1, 1) + timedelta(days=i) for i in range(61)]

    def bars(self, slope: str) -> list[Bar]:
        return [
            Bar(day, D("100") + D(slope) * i, D("30000000"))
            for i, day in enumerate(self.sessions)
        ]

    def test_rank_and_cash(self) -> None:
        result = calculate(
            self.sessions,
            {"a": self.bars(".2"), "b": self.bars(".1"), "c": self.bars("-.1")},
            {}, D("10000"), D("10000"),
        )
        self.assertEqual(result["ranked"], ["a", "b"])
        self.assertEqual(D(result["target_cash_weight"]), D(".50"))
        self.assertEqual(result["targets"][0]["action"], "INCREASE")
        self.assertEqual(result["targets"][2]["action"], "HOLD")
        self.assertFalse(result["can_auto_execute"])

    def test_weak_market_cash(self) -> None:
        result = calculate(
            self.sessions, {"a": self.bars("-.1")}, {"a": D(".25")},
            D("10000"), D("10000"),
        )
        self.assertEqual(D(result["target_cash_weight"]), D(1))
        self.assertEqual(result["targets"][0]["action"], "REDUCE")

    def test_drawdown_only_reduces(self) -> None:
        result = calculate(
            self.sessions, {"a": self.bars(".2"), "b": self.bars(".3")},
            {"a": D(".5")}, D("9000"), D("10000"),
        )
        self.assertEqual(result["reason"], "drawdown_reduce_only")
        self.assertEqual(D(result["target_cash_weight"]), D(1))

    def test_missing_window_blocks(self) -> None:
        with self.assertRaisesRegex(ValueError, "incomplete"):
            calculate(self.sessions, {"a": self.bars(".2")[:-1]}, {}, D(1), D(1))

    def test_unknown_holding_blocks(self) -> None:
        with self.assertRaisesRegex(ValueError, "holding"):
            calculate(
                self.sessions, {"a": self.bars(".2")}, {"b": D(".2")}, D(1), D(1)
            )

    def test_future_bar_blocks(self) -> None:
        extra = Bar(self.sessions[-1] + timedelta(days=1), D(110), D(30000000))
        with self.assertRaisesRegex(ValueError, "future"):
            calculate(self.sessions, {"a": self.bars(".2") + [extra]}, {}, D(1), D(1))

    def test_low_liquidity_not_selected(self) -> None:
        rows = [Bar(b.day, b.close, D(0)) for b in self.bars(".2")]
        result = calculate(self.sessions, {"a": rows}, {}, D(1), D(1))
        self.assertEqual(result["ranked"], [])
