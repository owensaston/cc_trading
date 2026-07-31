[CmdletBinding()]
param(
    [switch]$SkipPython,
    [switch]$SkipWeb
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot

$env:UV_CACHE_DIR = Join-Path $repoRoot ".tools\uv-cache"
$env:UV_PYTHON_INSTALL_DIR = Join-Path $repoRoot ".tools\uv-python"
$env:VCPKG_DOWNLOADS = Join-Path $repoRoot ".tools\vcpkg-downloads"
$env:VCPKG_DEFAULT_BINARY_CACHE = Join-Path $repoRoot ".tools\vcpkg-binary-cache"

function Assert-NativeSuccess([string]$Step) {
    if ($LASTEXITCODE -ne 0) {
        throw "$Step failed with exit code $LASTEXITCODE."
    }
}

Push-Location $repoRoot
try {
    if (-not $SkipPython) {
        uv python install 3.12
        Assert-NativeSuccess "Python installation"
        uv sync --python 3.12
        Assert-NativeSuccess "Python dependency sync"
    }

    if (-not $SkipWeb) {
        Push-Location (Join-Path $repoRoot "web")
        try {
            if (Test-Path -LiteralPath "package-lock.json") {
                npm ci
            } else {
                npm install
            }
            Assert-NativeSuccess "Web dependency installation"
        }
        finally {
            Pop-Location
        }
    }
}
finally {
    Pop-Location
}

Write-Output "Project dependencies are ready. Run tools/check.ps1 next."
