function Import-MsvcEnvironment {
    if (Get-Command cl -ErrorAction SilentlyContinue) {
        if (-not $env:VCPKG_ROOT -and (Test-Path -LiteralPath "C:\BuildTools\VC\vcpkg\vcpkg.exe")) {
            $env:VCPKG_ROOT = "C:\BuildTools\VC\vcpkg"
            $env:Path = "$env:VCPKG_ROOT;$env:Path"
        }
        return
    }

    $candidates = @(
        "C:\BuildTools\Common7\Tools\VsDevCmd.bat",
        "C:\Program Files\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\VsDevCmd.bat",
        "C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\Tools\VsDevCmd.bat"
    )
    $vsDevCmd = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $vsDevCmd) {
        throw "MSVC developer environment was not found. Install the Visual Studio C++ Build Tools workload."
    }

    $command = "`"`"$vsDevCmd`" -no_logo -arch=x64 -host_arch=x64 >nul && set`""
    $environment = & cmd.exe /d /s /c $command
    if ($LASTEXITCODE -ne 0) {
        throw "VsDevCmd.bat failed with exit code $LASTEXITCODE."
    }

    $developerPath = $environment |
        Where-Object { $_ -match "^(?i:PATH)=" -and $_ -match "\\VC\\Tools\\MSVC\\" } |
        Select-Object -First 1

    foreach ($line in $environment) {
        if ($line -match "^([^=]+)=(.*)$") {
            $name = $Matches[1]
            $value = $Matches[2]
            if ($name -ine "PATH") {
                Set-Item -Path "Env:$name" -Value $value
            }
        }
    }
    if ($developerPath) {
        $env:Path = $developerPath.Substring($developerPath.IndexOf("=") + 1)
    }

    if (-not (Get-Command cl -ErrorAction SilentlyContinue)) {
        throw "VsDevCmd.bat completed, but cl.exe is still unavailable."
    }

    if (-not $env:VCPKG_ROOT) {
        $bundledVcpkg = "C:\BuildTools\VC\vcpkg"
        if (Test-Path -LiteralPath (Join-Path $bundledVcpkg "vcpkg.exe")) {
            $env:VCPKG_ROOT = $bundledVcpkg
            $env:Path = "$bundledVcpkg;$env:Path"
        }
    }
}

Import-MsvcEnvironment
