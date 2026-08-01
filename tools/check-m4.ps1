[CmdletBinding()]
param(
    [switch]$RunDatabase,
    [switch]$RunE2E
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot

Push-Location $repoRoot
try {
    & (Join-Path $PSScriptRoot "check.ps1")
    if ($LASTEXITCODE -ne 0) { throw "Base repository gate failed." }

    if ($RunDatabase) {
        uv run quant-db upgrade
        if ($LASTEXITCODE -ne 0) { throw "M4 database migration failed." }
        uv run quant-db current
        if ($LASTEXITCODE -ne 0) { throw "M4 database revision check failed." }
        if (-not $env:QUANT_TEST_DATABASE_URL) {
            $env:QUANT_TEST_DATABASE_URL = $env:QUANT_DATABASE_URL
        }
        if (-not $env:QUANT_TEST_DATABASE_URL) {
            throw "Set QUANT_TEST_DATABASE_URL before running the PostgreSQL integration gate."
        }
        uv run pytest python/tests/integration --no-cov
        if ($LASTEXITCODE -ne 0) { throw "M4 PostgreSQL integration test failed." }
    }

    if ($RunE2E) {
        Push-Location (Join-Path $repoRoot "web")
        try {
            npm run test:e2e
            if ($LASTEXITCODE -ne 0) { throw "M4 browser workflow failed." }
        }
        finally { Pop-Location }
    }
}
finally { Pop-Location }

Write-Output "M4 checks passed."
