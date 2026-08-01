"""Export the deterministic M4 OpenAPI contract for Web type generation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from quant.api.main import create_app
from quant.config import Settings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("web/openapi.json"))
    args = parser.parse_args()
    payload = create_app(Settings(environment="test")).openapi()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
