"""Deterministic daily research report renderer for a locked strategy snapshot."""

from __future__ import annotations

import argparse
import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from quant.strategy.self_sustaining import StrategySnapshot, build_strategy


def build_daily_report(snapshot_payload: bytes) -> dict[str, Any]:
    """Evaluate one caller-supplied immutable snapshot and preserve its input hash."""
    snapshot = StrategySnapshot.model_validate_json(snapshot_payload)
    result = build_strategy(snapshot)
    return {
        "report_schema_version": "1.0",
        "strategy": {"name": "self_sustaining_dividend_low_volatility", "version": "1.0"},
        "as_of_date": result.as_of_date.isoformat(),
        "input_sha256": hashlib.sha256(snapshot_payload).hexdigest(),
        "signal_status": "RESEARCH_CANDIDATES_ONLY" if result.selected else "NO_ELIGIBLE_CANDIDATES",
        "actionable": False,
        "eligible_count": result.eligible_count,
        "selected": [
            {
                "rank": index,
                "instrument_id": row.instrument_id,
                "code": row.code,
                "industry": row.industry,
                "dividend_yield": str(row.dividend_yield),
                "volatility_60d": str(row.volatility_60d),
                "dividend_rank": str(row.dividend_rank),
                "low_volatility_rank": str(row.low_volatility_rank),
                "quality_rank": str(row.quality_rank),
                "composite_score": str(row.composite_score),
            }
            for index, row in enumerate(result.selected, start=1)
        ],
        "rejected": dict(sorted(result.rejected.items())),
        "execution_note": (
            "Research ranking only. This report is not a BUY/SELL order: portfolio "
            "constraints, C++ execution validation, backtest evaluation and Shadow "
            "approval have not been applied by this command."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Self-Sustaining 每日研究报告",
        "",
        f"- 决策日期：{report['as_of_date']}",
        f"- 策略版本：{report['strategy']['version']}",
        f"- 输入快照 SHA-256：`{report['input_sha256']}`",
        f"- 状态：**{report['signal_status']}**",
        f"- 合格候选：{report['eligible_count']}",
        "- 可执行交易：**否**",
        "",
        "## 候选排名",
        "",
        "| 排名 | 代码 | 行业 | 股息率 | 60日年化波动 | 综合分 |",
        "|---:|---|---|---:|---:|---:|",
    ]
    for row in report["selected"]:
        lines.append(
            f"| {row['rank']} | {row['code']} | {row['industry']} | "
            f"{_decimal_text(row['dividend_yield'])} | {_decimal_text(row['volatility_60d'])} | "
            f"{_decimal_text(row['composite_score'])} |"
        )
    if not report["selected"]:
        lines.append("| — | — | — | — | — | — |")
    lines.extend(["", "## 排除原因", ""])
    if report["rejected"]:
        lines.extend(f"- `{key}`：{reason}" for key, reason in report["rejected"].items())
    else:
        lines.append("- 无")
    lines.extend(["", f"> {report['execution_note']}", ""])
    return "\n".join(lines)


def _decimal_text(value: str) -> str:
    """Format decimal strings without binary floating-point conversion."""
    return f"{Decimal(value):.6f}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a Self-Sustaining daily research report.")
    parser.add_argument("--input", required=True, type=Path, help="Locked StrategySnapshot JSON file.")
    parser.add_argument("--output", type=Path, help="Output Markdown path; stdout when omitted.")
    parser.add_argument("--json-output", type=Path, help="Optional machine-readable JSON report path.")
    args = parser.parse_args()

    payload = args.input.read_bytes()
    report = build_daily_report(payload)
    markdown = render_markdown(report)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(markdown, encoding="utf-8")
    else:
        print(markdown)
    if args.json_output:
        args.json_output.parent.mkdir(parents=True, exist_ok=True)
        args.json_output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
