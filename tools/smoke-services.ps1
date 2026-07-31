[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "import-docker-environment.ps1")

$env:COMPOSE_PROJECT_NAME = "quant-m1-smoke"
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString("N")
$env:QUANT_APP_DB_PASSWORD = [guid]::NewGuid().ToString("N")
$compose = @(
    "compose",
    "--env-file", (Join-Path $repoRoot ".env.example"),
    "-f", (Join-Path $repoRoot "deploy\compose\compose.yml")
)

try {
    & docker @compose up -d --wait postgres redis
    if ($LASTEXITCODE -ne 0) {
        throw "Compose smoke services failed to start."
    }

    $role = & docker @compose exec -T postgres psql --username quant_admin --dbname quant --tuples-only --no-align --command "SELECT rolname FROM pg_roles WHERE rolname='quant_app';"
    if ($LASTEXITCODE -ne 0 -or $role.Trim() -ne "quant_app") {
        throw "PostgreSQL application role smoke check failed."
    }

    $pong = & docker @compose exec -T redis redis-cli ping
    if ($LASTEXITCODE -ne 0 -or $pong.Trim() -ne "PONG") {
        throw "Redis smoke check failed."
    }

    Write-Output "Service smoke test passed: PostgreSQL role=quant_app, Redis=PONG."
}
finally {
    # Only the explicitly named, disposable smoke project is removed.
    & docker @compose down --volumes --remove-orphans
}
