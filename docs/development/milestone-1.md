# Milestone 1: development environment and project skeleton

## Delivered foundation

- Git repository on branch `main`.
- C++20 static library, CLI and CTest target built with MSVC/CMake/Ninja/vcpkg.
- Isolated Python 3.12 package with validated settings, structured logging, FastAPI health endpoints and Worker entry point.
- Vue 3 + TypeScript + Vite dark-theme shell with Vitest and production build.
- Docker Compose services for PostgreSQL 17, Redis 7 and optional-profile MLflow.
- PowerShell bootstrap, environment doctor, full checks, service control and disposable service smoke test.

No market data, strategy, backtest or trading business behavior is implemented in this milestone.

## Installed toolchain on this machine

| Tool | Baseline |
|---|---|
| Python | uv-managed CPython 3.12.13 under `.tools`, virtual environment `.venv` |
| CMake / Ninja | Locked Python wheels, invoked through `uv run` |
| MSVC | Visual Studio 2022 Build Tools in `C:\BuildTools` |
| vcpkg | Build Tools bundle; pin a registry baseline before adding the first native dependency |
| Node/npm | Node 24 and committed `web/package-lock.json` |
| Containers | Docker Desktop per-user install, WSL2 Linux backend |
| WSL | Ubuntu 24.04, WSL version 2 |

## First-time setup

```powershell
& .\tools\bootstrap.ps1
& .\tools\doctor.ps1
& .\tools\check.ps1
```

`bootstrap.ps1` keeps uv caches and managed Python under ignored repository directories. It does not use the machine's VeighNa Python.

## Local service setup

Create a private configuration file and replace every password before the first persistent start:

```powershell
Copy-Item .env.example .env
code .env
```

Do not paste Tushare or other credentials into committed files. After editing `.env`:

```powershell
& .\tools\services.ps1 -Action up
& .\tools\services.ps1 -Action status
& .\tools\services.ps1 -Action down
```

Use `-IncludeMlflow` to enable the optional MLflow profile. `down` preserves persistent volumes.

For a disposable health test that creates no lasting volume:

```powershell
& .\tools\smoke-services.ps1
```

PostgreSQL is exposed on `127.0.0.1:15432`, not 5432, because this Windows installation reserves the range containing 5432 for Hyper-V. Redis uses `127.0.0.1:6379`. Both can be overridden in `.env`.

## Run the skeleton applications

API:

```powershell
uv run quant-api
```

Health endpoints:

```text
http://127.0.0.1:8000/api/v1/system/health/live
http://127.0.0.1:8000/api/v1/system/health/ready
http://127.0.0.1:8000/api/docs
```

Web, in a second PowerShell window:

```powershell
npm --prefix web run dev
```

Open `http://127.0.0.1:5173`. The Vite development proxy sends `/api` requests to the local API.

Worker configuration check:

```powershell
uv run quant-worker
```

## Verification performed

- Ruff and strict mypy passed.
- Python: 5 tests passed with coverage above the 80% gate.
- npm audit: zero known vulnerabilities at installation time.
- Vue/Vitest test passed and production bundle built.
- C++20 library/CLI built with MSVC 19.44; CTest passed 1/1.
- vcpkg manifest configure completed with repository-local caches.
- Compose configuration validated.
- PostgreSQL/Redis disposable smoke test passed, including `quant_app` role and Redis `PONG`.

## Acceptance checklist

- [x] Git and Monorepo skeleton initialized.
- [x] CMake, MSVC, Ninja and vcpkg verified by a real build.
- [x] Python 3.12 isolated from existing Python installations.
- [x] Node dependencies locked and audited.
- [x] PostgreSQL and Redis Compose services healthy in a smoke run.
- [x] MLflow available only through an optional profile.
- [x] Environment-only configuration and secret exclusions established.
- [x] Python structured logging and minimal API/Worker entry points established.
- [x] One-command code quality/build/test entry point established.
- [x] No quantitative business logic added.
