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
        uv run ruff check python database/migrations tools/smoke_metadata.py
        Assert-NativeSuccess "Ruff"
        uv run mypy
        Assert-NativeSuccess "mypy"
        $pytestTempRoot = Join-Path $repoRoot ".tools\pytest-temp"
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $pytestTempRoot) | Out-Null
        uv run pytest --basetemp $pytestTempRoot --cov=quant --cov-report=term-missing
        Assert-NativeSuccess "pytest"
    }

    if (-not $SkipWeb) {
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
        . (Join-Path $PSScriptRoot "import-msvc-environment.ps1")
        $env:VCPKG_DOWNLOADS = Join-Path $repoRoot ".tools\vcpkg-downloads"
        $env:VCPKG_DEFAULT_BINARY_CACHE = Join-Path $repoRoot ".tools\vcpkg-binary-cache"
        New-Item -ItemType Directory -Force -Path $env:VCPKG_DOWNLOADS | Out-Null
        New-Item -ItemType Directory -Force -Path $env:VCPKG_DEFAULT_BINARY_CACHE | Out-Null
        uv run cmake --fresh --preset windows-msvc-debug
        Assert-NativeSuccess "CMake configure"
        uv run cmake --build --preset windows-msvc-debug
        Assert-NativeSuccess "CMake build"
        uv run ctest --preset windows-msvc-debug
        Assert-NativeSuccess "CTest"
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
