[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

try {
    . (Join-Path $PSScriptRoot "import-msvc-environment.ps1")
}
catch {
    Write-Warning $_.Exception.Message
}
try {
    . (Join-Path $PSScriptRoot "import-docker-environment.ps1")
}
catch {
    Write-Warning $_.Exception.Message
}

$required = @(
    @{ Name = "git"; Command = "git" },
    @{ Name = "uv"; Command = "uv" },
    @{ Name = "Node.js"; Command = "node" },
    @{ Name = "npm"; Command = "npm" },
    @{ Name = "MSVC compiler"; Command = "cl" },
    @{ Name = "vcpkg"; Command = "vcpkg" },
    @{ Name = "Docker"; Command = "docker" }
)

$rows = foreach ($tool in $required) {
    $resolved = Get-Command $tool.Command -ErrorAction SilentlyContinue
    [PSCustomObject]@{
        Tool = $tool.Name
        Status = if ($resolved) { "OK" } else { "MISSING" }
        Path = if ($resolved) { $resolved.Source } else { "-" }
    }
}

$rows | Format-Table -AutoSize

$repoRoot = Split-Path -Parent $PSScriptRoot
$managedTools = @(
    (Join-Path $repoRoot ".venv\Scripts\cmake.exe"),
    (Join-Path $repoRoot ".venv\Scripts\ninja.exe")
)
$managedRows = $managedTools | ForEach-Object {
    [PSCustomObject]@{
        Tool = [System.IO.Path]::GetFileNameWithoutExtension($_)
        Status = if (Test-Path -LiteralPath $_) { "OK" } else { "MISSING" }
        Path = $_
    }
}
$managedRows | Format-Table -AutoSize

$missing = @($rows + $managedRows | Where-Object Status -eq "MISSING")
if ($missing.Count -gt 0) {
    Write-Error "Missing required tools: $($missing.Tool -join ', ')"
}

Write-Output "Environment prerequisites are available."
