# Milestone 4: authenticated API, durable worker and Web research loop

## Delivered workflow

M4 connects the existing immutable data snapshots and native M3 engine through one controlled path:

`login → strategy version → backtest task → worker child process → SSE → experiment → Web`

- `quant-auth bootstrap-admin` creates the only local administrator with an Argon2 password hash.
- FastAPI issues a 12-hour HttpOnly session and requires a matching CSRF cookie/header on mutations.
- Controlled Python strategies have immutable source hashes and JSON Schema parameters. Imports,
  private attributes, dynamic execution and system access are rejected before publication.
- PostgreSQL is the task state and event fact source. Workers claim with `SKIP LOCKED`, renew a
  30-second lease, retry only structured retryable failures and poll safely when Redis is absent.
- Each strategy runs in a child process with a 15-minute timeout and a 4 GiB Windows Job Object
  limit. Cancellation terminates the complete process tree.
- C++ reports optional daily progress through pybind without changing the M3 deterministic hash.
- Finalization verifies native artifacts and writes a separate hash-locked presentation curve for
  strategy equity/drawdown and the explicitly labelled 510300 ETF proxy benchmark.

## Local startup

After PostgreSQL and Redis are healthy, upgrade the database and initialize the administrator:

```powershell
uv run quant-db upgrade
uv run quant-auth bootstrap-admin
uv run quant-api
uv run quant-worker
Set-Location web
npm run dev
```

The browser entry is `http://127.0.0.1:5173`. Vite proxies `/api` to the loopback-only FastAPI
process, so the browser never receives database, Redis, native-core or data-lake access.

For a first local walkthrough, register the generated M3 engineering fixture after the database
migration. The explicit acknowledgement prevents the fixed test data from being mistaken for
research evidence:

```powershell
uv run python tools/generate_m3_fixture.py --output .tools/fixtures/m3/generated
uv run quant-data register-m3-fixture `
  --data-root .tools/fixtures/m3/generated `
  --confirm-engineering-fixture
```

## Verification

```powershell
& .\tools\check.ps1
$env:QUANT_TEST_DATABASE_URL = $env:QUANT_DATABASE_URL
& .\tools\check-m4.ps1 -RunDatabase
$env:QUANT_E2E_USERNAME = "admin"
$env:QUANT_E2E_PASSWORD = "<local password>"
& .\tools\check-m4.ps1 -RunDatabase -RunE2E
```

The default gate is offline. The database gate requires the local Compose services and an explicit
`QUANT_TEST_DATABASE_URL` so that tests can never target a database by accident. The browser
gate is explicit because it uses the locally initialized administrator; credentials remain only in
the current environment and are never written to fixtures or reports.

Free-form imports, multiple users, public hosting, data-ingestion pages, experiment comparison,
MLflow mirroring and simulated trading remain outside M4.
