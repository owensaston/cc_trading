function Import-DockerEnvironment {
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        return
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

    $env:Path = "$dockerDirectory;$env:Path"
}

Import-DockerEnvironment
