[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "import-docker-environment.ps1")

$env:COMPOSE_PROJECT_NAME = "quant-m1-smoke"
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString("N")
$env:QUANT_APP_DB_PASSWORD = [guid]::NewGuid().ToString("N")
$env:QUANT_DATABASE_URL = "postgresql://quant_app:$($env:QUANT_APP_DB_PASSWORD)@127.0.0.1:15432/quant"
$env:UV_CACHE_DIR = Join-Path $repoRoot ".tools\uv-cache"
$env:UV_PYTHON_INSTALL_DIR = Join-Path $repoRoot ".tools\uv-python"
$compose = @(
    "compose",
    "--env-file", (Join-Path $repoRoot ".env.example"),
    "-f", (Join-Path $repoRoot "deploy\compose\compose.yml")
)

try {
    & $QuantDockerCommand @compose up -d --wait postgres redis
    if ($LASTEXITCODE -ne 0) {
        throw "Compose smoke services failed to start."
    }

    $role = & $QuantDockerCommand @compose exec -T postgres psql --username quant_admin --dbname quant --tuples-only --no-align --command "SELECT rolname FROM pg_roles WHERE rolname='quant_app';"
    if ($LASTEXITCODE -ne 0 -or $role.Trim() -ne "quant_app") {
        throw "PostgreSQL application role smoke check failed."
    }

    $pong = & $QuantDockerCommand @compose exec -T redis redis-cli ping
    if ($LASTEXITCODE -ne 0 -or $pong.Trim() -ne "PONG") {
        throw "Redis smoke check failed."
    }

    Push-Location $repoRoot
    try {
        uv run --offline quant-db upgrade
        if ($LASTEXITCODE -ne 0) {
            throw "Alembic migration smoke check failed."
        }
        uv run --offline python tools/smoke_metadata.py
        if ($LASTEXITCODE -ne 0) {
            throw "PostgreSQL metadata repository smoke check failed."
        }
    }
    finally {
        Pop-Location
    }

    $table = & $QuantDockerCommand @compose exec -T postgres psql --username quant_admin --dbname quant --tuples-only --no-align --command "SELECT to_regclass('public.dataset_versions');"
    if ($LASTEXITCODE -ne 0 -or $table.Trim() -ne "dataset_versions") {
        throw "Milestone-2 metadata table smoke check failed."
    }

    Write-Output "Service smoke test passed: PostgreSQL repository, immutable versions and Redis PONG."
}
finally {
    # Only the explicitly named, disposable smoke project is removed.
    & $QuantDockerCommand @compose down --volumes --remove-orphans
}
