function Import-DockerEnvironment {
    $existing = Get-Command docker -ErrorAction SilentlyContinue
    if ($existing) {
        return $existing.Source
    }

    $candidateDirectories = @()
    if ($env:QUANT_DOCKER_BIN) {
        $candidateDirectories += $env:QUANT_DOCKER_BIN
    }
    if ($env:LOCALAPPDATA) {
        $candidateDirectories += Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin"
    }
    $candidateDirectories += "C:\Program Files\Docker\Docker\resources\bin"
    $candidateDirectories += Get-ChildItem -LiteralPath "C:\Users" -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Join-Path $_.FullName "AppData\Local\Programs\DockerDesktop\resources\bin" }
    $dockerDirectory = $candidateDirectories |
        Where-Object { Test-Path -LiteralPath (Join-Path $_ "docker.exe") } |
        Select-Object -First 1

    if (-not $dockerDirectory) {
        throw "Docker CLI was not found. Install Docker Desktop with the WSL2 backend."
    }

    $dockerCommand = Join-Path $dockerDirectory "docker.exe"
    $env:Path = "$dockerDirectory;$env:Path"
    return $dockerCommand
}

$script:QuantDockerCommand = Import-DockerEnvironment
