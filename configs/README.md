# Configuration

Runtime configuration is environment-driven and validated by `quant.config.Settings`.

1. Copy `.env.example` to `.env`.
2. Replace all local passwords before starting services.
3. Keep `.env`, tokens, NAS credentials and machine-specific paths out of Git.
4. Use `QUANT_`-prefixed variables for application settings; Compose bootstrap variables are documented in `.env.example`.

Milestone 2 adds local/NAS data roots, provider timeout/retry/rate limits, Parquet target
size, quality coverage thresholds and staging retention. `QUANT_TUSHARE_TOKEN` is
optional and must exist only in the untracked `.env`; an absent token disables the
Tushare adapter without failing application startup.

Milestone 5 adds `QUANT_LOGIN_RATE_LIMIT` (failed-login attempts per identity per 300 s,
default 5; raise it for local E2E runs). The provider hard timeout
(`QUANT_PROVIDER_TIMEOUT_SECONDS`) also bounds every AKShare socket call, and the
segment/probe runner terminates provider subprocesses that exceed it.

PostgreSQL defaults to host port `15432` because Windows/Hyper-V may reserve the standard `5432` range. Containers still listen on PostgreSQL's standard internal port. Both host ports remain configurable. The API defaults to `8500` (port `8000` falls inside the Hyper-V reserved range on this machine); the Vite dev proxy targets it and can be overridden with `QUANT_WEB_API_PROXY`.

C++ domain code does not read environment variables directly. The Python application layer validates configuration and later passes a versioned request to C++.
