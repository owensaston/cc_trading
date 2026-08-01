# Milestone 5: reproducibility and candlestick research view

M5 is the next planned milestone. It extends the completed M4 research loop without changing the
native matching or accounting rules.

## Planned outcomes

- Replay an experiment from its immutable strategy version, data snapshot, request, rule versions,
  environment lock and random seed, then verify the deterministic result hash.
- Compare and archive multiple experiments, with optional MLflow mirroring that never replaces the
  repository manifests or PostgreSQL index as the fact source.
- Add a snapshot-scoped market-data API and Web candlestick workspace with daily OHLC candles,
  volume, actual/adjusted price switching and date/instrument navigation.
- Overlay suspension, ST and price-limit state, plus experiment orders, fills and rejections, while
  clearly distinguishing signal dates from T+1 execution dates.

## Safety and acceptance

- Candles, volume, market state and experiment markers must resolve to the same immutable snapshot.
- The API verifies manifest and Parquet hashes, reads only allow-listed columns and date ranges, and
  rejects absolute paths, traversal, unpublished versions and future-data access.
- The fixed M3 fixture is the deterministic regression source; online AKShare data remains a manual
  smoke-test input and is never presented as proof that survivorship bias is resolved.
- M5 exits only when experiment replay hashes match and Web chart rows/markers reconcile exactly to
  the source Parquet and experiment artifacts.
