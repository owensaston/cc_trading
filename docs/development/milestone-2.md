# Milestone 2: data infrastructure

## Delivered capabilities

- Versioned Arrow contracts for instruments, calendars, real daily bars, adjustment
  factors, trading status, price limits, adjusted bars, manifests and quality reports.
- Synchronous `MarketDataProvider` contract, live AKShare adapter and credential-safe
  Tushare capability skeleton.
- Bronze capture, deterministic normalization, Decimal/Parquet publication, quality
  quarantine, immutable manifests, content idempotency and optional verified NAS copies.
- Pre-collection request idempotency, stable collection segments, Bronze checkpoints and
  retry of only missing or failed segments. Online provider calls have a hard process timeout.
- Exact Arrow contract validation, provider schema-drift quarantine, instrument-effective-date
  checks and coverage comparisons scoped to one logical request series.
- Immutable data snapshots that pin the published instruments, calendar, real/adjusted bars,
  trading-status and price-limit versions consumed by a backtest.
- PostgreSQL metadata tables and Alembic migration for instruments, identifiers, data
  tasks, task segments, schema observations, versions, files, quality reports, snapshots and
  independent NAS archive attempts.
- Manual `quant-data` and `quant-db` commands. Web, Redis Worker orchestration and C++
  readers remain outside M2.

Every version reports `survivorship_bias_status=unresolved`; free-source coverage is not
presented as a complete point-in-time history.

## Database setup

Start PostgreSQL and Redis, then apply the forward migration:

```powershell
& .\tools\services.ps1 -Action up
uv run quant-db upgrade
uv run quant-db current
uv run quant-data doctor
```

The disposable service test creates PostgreSQL/Redis, applies the M2 migration, checks
the metadata table and removes its containers and volumes:

```powershell
& .\tools\smoke-services.ps1
```

## Manual collection

```powershell
uv run quant-data ingest --provider akshare --dataset instruments
uv run quant-data ingest --provider akshare --dataset trade_calendar `
  --exchange SSE --start-date 2024-01-02 --end-date 2024-01-31

uv run quant-data ingest --provider akshare --dataset daily_bars `
  --start-date 2024-01-02 --end-date 2024-01-31 `
  --instrument 600000.SSE:equity `
  --instrument 000001.SZSE:equity `
  --instrument 510300.SSE:etf
```

Inspect, verify, archive and clean staging data:

```powershell
uv run quant-data versions
uv run quant-data verify --version-id <immutable-version-id>
uv run quant-data archive --version-id <immutable-version-id>
uv run quant-data cleanup
```

`cleanup` is a dry run unless `--apply` is supplied and only operates below the
configured staging root.

Create and verify an immutable data snapshot after all required members have been published:

```powershell
uv run quant-data snapshot create --start-date 2024-01-02 --end-date 2024-01-31 `
  --member instruments=<version-id> `
  --member trade_calendar=<version-id> `
  --member daily_bars=<version-id> `
  --member adjusted_daily_bars=<version-id> `
  --member trading_status=<version-id> `
  --member price_limits=<version-id>
uv run quant-data snapshot show --snapshot-id <snapshot-id>
uv run quant-data snapshot verify --snapshot-id <snapshot-id>
```

## Acceptance

Default tests never call a market-data website:

```powershell
& .\tools\check.ps1
```

The explicit online probe is non-blocking for CI and returns a structured retryable
error when a proxy or upstream endpoint is unavailable:

```powershell
uv run quant-data smoke-akshare
```

AKShare daily-bar volume is recorded as lots in Bronze and converted to shares in
Silver. `daily_bars` contains only observed bars; absence is not turned into a fabricated
suspension bar. Calendar capability ends at the maximum date actually returned.

Verified strict-closure evidence:

- 30 offline Python tests pass with branch coverage above the 80% gate; the complete Python
  gate was run successfully twice with a fresh temporary directory each time.
- Ruff and strict mypy pass.
- PostgreSQL 17 forward migrations and Redis health pass in a disposable Docker run.
- Duplicate normalized content reuses one version; invalid OHLC data is quarantined.
- Segment resume, exact Schema checks, snapshot integrity, Parquet hashes and immutable NAS
  archive-attempt semantics are covered by offline tests.
- The live AKShare probe remains environment-dependent and is not reported as passed
  when a proxy or upstream source refuses the request.
