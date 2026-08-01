# Milestone 2: data infrastructure

## Delivered capabilities

- Versioned Arrow contracts for instruments, calendars, real daily bars, adjustment
  factors, trading status, price limits, adjusted bars, manifests and quality reports.
- Synchronous `MarketDataProvider` contract, live AKShare adapter and credential-safe
  Tushare capability skeleton.
- Bronze capture, deterministic normalization, Decimal/Parquet publication, quality
  quarantine, immutable manifests, content idempotency and optional verified NAS copies.
- PostgreSQL metadata tables and Alembic migration for instruments, identifiers, data
  tasks, versions, files and quality reports.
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

Verified delivery evidence:

- 17 offline Python tests pass with branch coverage above the 80% gate.
- Ruff and strict mypy pass.
- PostgreSQL 17 migration and Redis health pass in a disposable Docker run.
- Duplicate normalized content reuses one version; invalid OHLC data is quarantined.
- Parquet hashes and optional local-directory NAS simulation are verified.
- The live AKShare probe remains environment-dependent and is not reported as passed
  when a proxy or upstream source refuses the request.
