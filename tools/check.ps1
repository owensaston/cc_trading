[CmdletBinding()]
param(
    [switch]$SkipCpp,
    [switch]$SkipPython,
    [switch]$SkipWeb,
    [switch]$SkipCompose
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$env:UV_CACHE_DIR = Join-Path $repoRoot ".tools\uv-cache"
$env:UV_PYTHON_INSTALL_DIR = Join-Path $repoRoot ".tools\uv-python"

function Assert-NativeSuccess([string]$Step) {
    if ($LASTEXITCODE -ne 0) {
        throw "$Step failed with exit code $LASTEXITCODE."
    }
}

Push-Location $repoRoot
try {
    if (-not $SkipPython) {
        uv run ruff check python database/migrations tools
        Assert-NativeSuccess "Ruff"
        uv run mypy
        Assert-NativeSuccess "mypy"
        $pytestRunsRoot = "C:\tmp\quant-pytest-runs"
        $pytestTempRoot = Join-Path $pytestRunsRoot ("run-{0}-{1}" -f $PID, [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Force -Path $pytestRunsRoot | Out-Null
        New-Item -ItemType Directory -Force -Path $pytestTempRoot | Out-Null
        try {
            uv run pytest --basetemp $pytestTempRoot --cov=quant --cov-report=term-missing
            Assert-NativeSuccess "pytest"
        }
        finally {
            Remove-Item -LiteralPath $pytestTempRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    if (-not $SkipWeb) {
        uv run python tools/export_openapi.py --output web/openapi.json
        Assert-NativeSuccess "OpenAPI export"
        Push-Location (Join-Path $repoRoot "web")
        try {
            npm run check
            Assert-NativeSuccess "Web checks"
        }
        finally {
            Pop-Location
        }
    }

    if (-not $SkipCpp) {
        uv run python tools/generate_m3_fixture.py --output .tools/fixtures/m3/generated
        Assert-NativeSuccess "M3 fixture generation"
        . (Join-Path $PSScriptRoot "import-msvc-environment.ps1")
        uv run cmake --fresh --preset windows-msvc-wheel-release
        Assert-NativeSuccess "CMake configure"
        uv run cmake --build --preset windows-msvc-wheel-release
        Assert-NativeSuccess "CMake build"
        uv run ctest --preset windows-msvc-wheel-release
        Assert-NativeSuccess "CTest"
        uv run cmake --install build/windows-msvc-wheel-release --config Release
        Assert-NativeSuccess "pybind installation"
        $nativePytestRunsRoot = "C:\tmp\quant-pytest-runs"
        $nativePytestTempRoot = Join-Path $nativePytestRunsRoot ("native-{0}-{1}" -f $PID, [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Force -Path $nativePytestRunsRoot | Out-Null
        New-Item -ItemType Directory -Force -Path $nativePytestTempRoot | Out-Null
        try {
            uv run pytest python/tests/native --no-cov --basetemp $nativePytestTempRoot
            Assert-NativeSuccess "Python native contract tests"
        }
        finally {
            Remove-Item -LiteralPath $nativePytestTempRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    if (-not $SkipCompose) {
        . (Join-Path $PSScriptRoot "import-docker-environment.ps1")
        & $QuantDockerCommand compose --env-file .env.example -f deploy/compose/compose.yml config --quiet
        Assert-NativeSuccess "Docker Compose validation"
    }
}
finally {
    Pop-Location
}

Write-Output "All selected checks passed."
