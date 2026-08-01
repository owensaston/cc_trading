"""Isolated child-process runner for one controlled backtest."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from quant.backtest import BacktestRequest, run
from quant.control.runtime import compile_strategy


def emit(event: str, payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps({"event": event, "payload": payload}, default=str) + "\n")
    sys.stdout.flush()


def execute(input_path: Path) -> int:
    payload = json.loads(input_path.read_text(encoding="utf-8"))
    callback = compile_strategy(
        payload["source"], payload["parameters"],
        lambda message: emit("strategy.log", {"message": message}),
    )
    emit("runner.started", {"phase": "running", "progress": 5})
    result = run(
        BacktestRequest.model_validate(payload["request"]), callback,
        data_root=Path(payload["data_root"]), artifact_root=Path(payload["artifact_root"]),
        progress=lambda value: emit("backtest.progress", {
            **value,
            "progress": 5 + int(value["completed_days"] * 80 / value["total_days"]),
        }),
    )
    emit("runner.completed", {"phase": "finalizing", "progress": 90,
                               "result": json.loads(result.model_dump_json())})
    return 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        raise SystemExit(execute(args.input))
    except Exception as error:
        emit("runner.failed", {"code": getattr(error, "code", "STRATEGY_EXECUTION_FAILED"),
                               "summary": str(error), "retryable": bool(getattr(error, "retryable", False)),
                               "details": getattr(error, "details", {})})
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
