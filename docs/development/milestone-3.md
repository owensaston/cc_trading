# Milestone 3: native minimum backtest core

## Delivered core

- C++20 four-decimal `Price`/`Money`, high-precision `Rate`/`Weight`, wide-integer
  multiplication, explicit half-up rounding and overflow checks.
- Domain interfaces `IDataPortal`, `IStrategy`, `IRiskManager`, `IMatcher`,
  `IAccountLedger`, `IPerformanceAnalyzer` and the single `BacktestApplicationService` entry.
- `ManifestDataPortal`, which accepts an immutable data snapshot, validates snapshot/member/file
  SHA-256 values, reads only required columns and overlapping date row groups, and converts Arrow
  Decimal values without passing through binary floating point.
- Deterministic daily event loop with next-open execution, T+1 availability, 100-share buy lots,
  suspension/limit handling, previous-visible-day liquidity, partial fills, versioned fees,
  cash dividends and integral share-ratio actions.
- Built-in and Python-callback 20/60-day SMA strategies, point-in-time-safe history access,
  eight baseline performance metrics, immutable ledger entries, target snapshots, experiment
  Journal, immutable experiment control files and a deterministic result hash.
- Structured JSON CLI and the `quant.backtest` Python facade backed by pybind11.
- ZSTD Parquet detail artifacts for daily assets, positions, targets, orders, fills, rejections,
  ledger entries and Journal events. The experiment verifier checks every SHA-256, Parquet row
  count, Manifest self-hash and the domain-result hash derived from the experiment ID.

The baseline strategy validates the engineering chain only; its return is not an investment or
research conclusion.

## Reproducible fixture

The committed fixture specification and Decimal inputs generate an ignored local Parquet snapshot
with 85 trading days and three instruments:

```powershell
uv run python tools/generate_m3_fixture.py --output .tools/fixtures/m3/generated
```

The fixture covers SMA warm-up/crossover, T+1, lot rounding, insufficient cash, minimum commission,
suspension/resumption, price-limit rejection, participation limits, ST state, cash dividend and
share-ratio actions. Generated Parquet files are intentionally not committed.

## Build and test on Windows

The default offline-capable build reuses the Arrow/Parquet libraries shipped by the uv-locked
PyArrow wheel and discovers pybind11 from the same Python 3.12 environment. `nlohmann/json` is
vendored with its upstream MIT license; the small test harness and MSVC wide-integer/BCrypt paths
remove Boost, Catch2 and OpenSSL from the default Windows build. The full vcpkg manifest remains
available and pins the 2026-06-24 registry commit.

Run the repository gate from PowerShell; the script imports the installed MSVC environment:

```powershell
& .\tools\check.ps1
```

The native part performs fixture generation, an ABI-compatible MSVC Release build with at most four
jobs, CTest, app-local installation of `_quant_core.pyd` and Arrow runtime DLLs, and Python native
contract tests. Do not link the binary PyArrow wheel to a Debug-CRT extension.

Manual CLI usage after a successful build:

```powershell
& .\build\windows-msvc-wheel-release\cpp\quant_core_cli.exe version
& .\build\windows-msvc-wheel-release\cpp\quant_core_cli.exe backtest `
  --request .tools\fixtures\m3\generated\backtest-request.json `
  --data-root .tools\fixtures\m3\generated `
  --artifact-root .tools\fixtures\m3\artifacts
& .\build\windows-msvc-wheel-release\cpp\quant_core_cli.exe verify-experiment `
  --experiment-id <experiment-id> --artifact-root .tools\fixtures\m3\artifacts
```

## Verification status

- Python suite: 32 passed with 83.20% branch-aware coverage; the two native contract tests also pass
  independently after installation.
- Windows MSVC Release, CTest, CLI startup, pybind import and app-local Arrow/Parquet runtime loading
  pass without downloading vcpkg artifacts.
- The built-in and Python-callback strategies produce identical deterministic hashes; the native
  verifier accepts intact artifacts and rejects tampering.
- The generated snapshot completed twice with deterministic result hash
  `d0fbd5161bcfd459f3c27c02899c90c1f84731ad19abe4ea94b0f0c2b01327de`; its experiment Manifest,
  member hashes and recomputed domain-result hash verified successfully.
- `ManifestDataPortal` verifies every selected file, skips out-of-window partitions, requests only
  the columns required by each dataset, prunes row groups using exact Date32 min/max statistics and
  applies final universe/date filtering in the domain reader.
- Web build and tests and Docker Compose configuration validation pass as repository-wide regression
  gates. M3 is complete; M4 is the next milestone.

The required manual AKShare probe returned a retryable `DEPENDENCY_UNAVAILABLE` result, so it is
correctly non-green and non-blocking. The credential-free structured evidence is stored in
[`evidence/m3-akshare-smoke-20260801.json`](evidence/m3-akshare-smoke-20260801.json).

## Public protocol

`BacktestRequest` 1.1 requires an immutable `data_snapshot_id`, strategy snapshot, universe, date
window, execution/fee versions, slippage, maximum participation rate, risk configuration, initial
cash and random seed. All decimal values cross JSON/Python boundaries as strings.

Python entry points:

```python
from pathlib import Path

from quant.backtest import BacktestRequest, SmaTrendStrategy, run

request = BacktestRequest.model_validate(payload)
result = run(
    request,
    strategy=SmaTrendStrategy("510300.SSE", 20, 60),
    data_root=Path(".tools/fixtures/m3/generated"),
    artifact_root=Path(".tools/fixtures/m3/artifacts"),
)
```

FastAPI, Redis Worker orchestration, Web result pages and PostgreSQL experiment indexing remain M4.
