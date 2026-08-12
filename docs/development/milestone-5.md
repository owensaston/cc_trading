# Milestone 5: reproducibility and candlestick research view

M5 extends the completed M4 research loop without changing the native matching or
accounting rules. The engine's deterministic result hash is unchanged. M5 is
implemented and is the foundation for the M6 lifecycle and portfolio workflow.

## Delivered outcomes

### Experiment replay and hash verification

- `POST /api/v1/experiments/{id}/replay` submits a `replay` task with the standard
  idempotency-key contract; `GET /api/v1/experiments/{id}/replays` lists every replay.
- The worker re-verifies the experiment artifacts, reads the immutable `request.json`,
  resolves the strategy (built-in `sma_20_60` or the immutable `strategy_versions.source`
  for `controlled_python`), and re-executes the engine **into an isolated replay artifact
  root** (`artifact_root/replays/<task_id>`), so the engine's cache-hit path can never
  skip real execution.
- The recomputed `deterministic_result_hash` is compared against the stored hash and
  recorded in `experiment_replays` (engine version, git SHA, producer code hash,
  expected/replay hash, `hash_matched`). A mismatch is recorded, not failed: it is the
  evidence that the environment drifted.
- Replay reuses the existing child-process sandbox: AST-restricted strategy, 15-minute
  timeout, 4 GiB job limit, cancellation and lease supervision.

### Experiment provenance

- `experiments` now records `engine_version`, `producer_git_sha`, `producer_code_hash`
  and `environment_lock_sha256` (canonical hash of the three), captured by the worker
  (`quant.provenance`). The native experiment manifest gains `engine_version` and bumps
  `experiment_manifest_version` to `1.1`; the deterministic hash does not include the
  manifest, so the M3 golden hash `d0fbd5…` is unchanged and verified by native tests.
- Lists (`experiments`, `tasks`, `strategies`) support `limit`/`offset` and return
  `total`; `experiments` also filters by `data_snapshot_id`/`strategy_version_id`.

### Comparison and archive

- `GET /api/v1/experiments/compare?ids=a,b` (2–6 experiments) verifies every
  presentation curve, aligns them on common trading dates and returns metrics plus
  normalized series for the comparison page.
- `POST /api/v1/experiments/{id}/archive` submits an `archive` task that copies the
  verified artifact directory to `nas_archive_root` (staging + atomic rename) and
  re-verifies every file SHA-256. `experiment_archive_attempts` records each attempt;
  the experiment detail response includes the latest attempt. Archive root must be
  configured or the task fails with `ARCHIVE_ROOT_UNAVAILABLE`.
- MLflow mirroring stays out of M5: the compose profile remains optional and unused.

### Snapshot-scoped market-data API

- `GET /api/v1/data/snapshots/{id}/bars?instrument_id=&start_date=&end_date=&price=actual|qfq|hfq`
  serves daily OHLC, volume, turnover, trading status, price limits, a computed
  `limit_hit` (`none|upper|lower`, engine semantics: open vs limits), static `is_st`
  and adjustment policy/factor for adjusted modes.
- Backed by `quant.data.snapshot_reader.SnapshotMarketReader`, the Python equivalent of
  the C++ `ManifestDataPortal`: snapshot manifest hash/identity, member manifest hash,
  per-file SHA-256, allow-listed columns, `year=/month=` partition pruning and date
  window validation. Rejects absolute paths/traversal, unpublished snapshots, missing
  instruments, windows outside the snapshot coverage and unavailable adjustment
  policies, with structured error codes.

### Web candlestick workspace and comparison page

- `/market` (`MarketView` + reusable `CandleChart`): snapshot → instrument → date range →
  实际/前复权/后复权 switch → optional experiment overlay. Markers distinguish signal
  dates (orders on `created_date`) from T+1 execution dates (fills) and rejections, with
  an explicit legend; candles follow the A-share red-up/green-down convention.
- Instrument selection is a searchable picker (`InstrumentPicker`): filter by
  local code / name / exchange, entries render as `600000.SSE 浦发银行` with an ST
  marker, and keyboard navigation is supported.
- `GET /data/snapshots/{id}/instruments?with_bars=true` lists only instruments that
  actually have daily bars in the snapshot (`scope: "with_bars"`); the workspace
  defaults to this scope and offers a "显示全部证券" switch. Selecting an instrument
  without daily bars shows an explicit empty state instead of a blank chart.
- `/experiments/compare?ids=` renders aligned normalized curves and the metrics table;
  `ExperimentsView` gains multi-select (2–6), pagination, replay and archive actions;
  `ExperimentView` shows provenance, replay records and the latest archive attempt.
- M4 wrap-up: `TaskView` SSE resumes via `Last-Event-ID`/`after` cursor with
  sessionStorage persistence; `StrategiesView` gains archive/restore with an archived
  filter; all lists paginate.

## Safety and acceptance

- Candles, volume, market state and experiment markers resolve to the same immutable
  snapshot; the API verifies manifest and Parquet hashes on every read and rejects
  windows beyond the snapshot coverage.
- The fixed M3 fixture remains the deterministic regression source: native tests assert
  the golden hash is unchanged, replay unit tests assert hash match/mismatch recording,
  and the snapshot reader tests build synthetic hash-locked snapshots including
  tamper detection.
- M5 exit gate: `tools/check.ps1` (ruff/mypy/pytest ≥80%/OpenAPI/web/native) plus
  `check-m4.ps1 -RunDatabase -RunE2E` (replay task and market workspace in real
  Chrome against PostgreSQL).

## Verification

```powershell
& .\tools\check.ps1
$env:QUANT_TEST_DATABASE_URL = $env:QUANT_DATABASE_URL
& .\tools\check-m4.ps1 -RunDatabase
$env:QUANT_E2E_USERNAME = "admin"
$env:QUANT_E2E_PASSWORD = "<local password>"
& .\tools\check-m4.ps1 -RunDatabase -RunE2E
```

## Live data acquisition (verified)

- The AKShare adapter was switched from the blocked Eastmoney endpoint to the
  Sina source: `stock_zh_a_daily` (equity) and `fund_etf_hist_sina` (ETF), with
  volume reported in shares and `prev_close` derived from the previous row.
- A default socket timeout is injected into every AKShare request (the library
  passes none), and `run_with_hard_timeout` now drains the result pipe while
  the child runs — Windows anonymous pipes buffer only a few KiB, so the old
  join-then-read order deadlocked on any result larger than the pipe buffer.
- Verified against real data: `600000.SSE` / `000001.SZSE` daily bars and qfq
  factors for 2024 were collected, published, derived to Gold adjusted bars,
  and registered in a real-data snapshot (`019fcc16-…`, 2024-01-02 → 2024-12-31)
  that the candlestick workspace renders.
- Data boundaries on live data: Sina prepends a `1900-01-01` baseline factor row
  (now filtered), ETF adjustment factors are unsupported, and AKShare does not
  publish `trading_status` / `price_limits`. The native backtest portal therefore
  treats these two datasets as optional members (ADR-0005): snapshots without
  them trade with no suspension/limit constraints (status defaults to `trading`,
  no price-limit rejections; `unknown`/`suspended` handling is unchanged), so the
  real-data snapshot backtests end to end. The M3 fixture has exited the runtime:
  the research workspace, backtest page and E2E loop all run on real data, and
  the fixture remains only as the offline native regression input (`.tools`).
  The fixture's published `dataset_versions` rows remain in PostgreSQL by design
  (immutable published versions cannot be deleted) and are visible only in the
  data-center version list.
- Market-state boundaries are closed by rule derivation (ADR-0006):
  `quant-data derive-market-state` computes `price_limits` (cn-2024-v1 board
  table, 0.01 CNY tick) and `trading_status` (locked calendar ∩ listing window,
  missing bars = suspended) into the gold layer, and `quant-data derive-etf-factors`
  infers ETF adjustment factors from Tencent adjusted closes. Real-data snapshots
  are six-member again: price-limit rejections and suspension retention are
  active in real backtests (verified: a 2024 SMA run on 600000.SSE produced one
  limit rejection). ETF instruments are synthesized into the instruments member
  with `source=derived-listing` since AKShare publishes only equities.
- Two M2-era defects were fixed forward: the dataset-version immutable trigger
  returned `NEW` inside a `BEFORE DELETE` hook (silently blocking deletion of
  quarantined rows; migration `20260804_0006` returns `OLD`), and Bronze
  checkpoint records were reloaded as plain dicts instead of pydantic records.
- `QUANT_LOGIN_RATE_LIMIT` configures the failed-login limiter (default 5 per
  300 s); local E2E runs may raise it.

## Tushare supplementary source (verified framework)

- `TushareProvider` implements the full capability surface against the Tushare
  HTTP API (no SDK dependency): `stock_basic`, `trade_cal`, `daily`, `adj_factor`,
  `suspend_d` and `stk_limit`, with the token kept secret and never logged.
- Credential and credit tiers are declared in `capabilities()`: free 120-point
  accounts can serve `daily`/`adj_factor`; instruments, calendar, suspension and
  price limits require higher credits and fail with structured errors instead of
  empty successes. `suspend_d` lists confirmed suspension days only, so the
  provider fills every trading day from the Tushare calendar (non-listed days
  report `trading`).
- `uv run quant-data ingest --provider tushare --dataset ...` selects the source;
  `quant-data doctor` reports the configured capability state. Verified against
  the live API: an invalid token yields `AUTHENTICATION_REQUIRED`, never a leak.
- The adapter is unit-tested with an injected HTTP client (mapping, volume
  lots→shares, calendar fill, error-code mapping).

## Follow-up milestone

M6 is implemented in [milestone-6.md](milestone-6.md). Time-varying ST history,
ingestion pages, free-form imports, multiple users, public hosting and MLflow
mirroring remain outside the current scope.
