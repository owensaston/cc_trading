[CmdletBinding()]
param(
    [ValidateSet("up", "down", "status", "logs")]
    [string]$Action = "status",
    [switch]$IncludeMlflow
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $repoRoot ".env"
$composeFile = Join-Path $repoRoot "deploy\compose\compose.yml"

. (Join-Path $PSScriptRoot "import-docker-environment.ps1")

if (-not (Test-Path -LiteralPath $envFile)) {
    throw "Create .env from .env.example and replace local passwords first."
}

$common = @("compose", "--env-file", $envFile, "-f", $composeFile)
if ($IncludeMlflow) {
    $common += @("--profile", "mlflow")
}

switch ($Action) {
    "up" { & $QuantDockerCommand @common up -d --wait }
    "down" { & $QuantDockerCommand @common down }
    "status" { & $QuantDockerCommand @common ps }
    "logs" { & $QuantDockerCommand @common logs --tail 200 }
}

if ($LASTEXITCODE -ne 0) {
    throw "Docker Compose action '$Action' failed with exit code $LASTEXITCODE."
}
