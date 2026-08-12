# Milestone 1 troubleshooting

## `python` points to VeighNa or Python 3.13

This is expected. Do not activate or modify that environment. Use:

```powershell
uv run python --version
```

The result must be Python 3.12.x.

## uv cannot create its default cache

Use the repository scripts; they set `UV_CACHE_DIR` and `UV_PYTHON_INSTALL_DIR` under ignored `.tools` paths.

## `cl.exe` is not on PATH

Do not modify the permanent PATH. The build script imports `C:\BuildTools\Common7\Tools\VsDevCmd.bat` automatically. Diagnose with:

```powershell
. .\tools\import-msvc-environment.ps1
cl
```

## vcpkg tries to write under the user profile

M3 的默认 Windows 门禁不下载 vcpkg 依赖，而是复用 uv 环境中 PyArrow wheel 的 C++ 库。需要验证完整 vcpkg 构建时，再使用 `windows-msvc-debug` 或 `windows-msvc-release` 预设，并把 `VCPKG_DOWNLOADS` 与 binary cache 指向仓库内 `.tools`。

## PyArrow wheel 原生扩展在 Debug 模式崩溃

二进制 PyArrow wheel 使用 Release CRT。必须使用 `windows-msvc-wheel-release` 预设，不能让 Debug CRT 的 C++ 对象跨越 Arrow DLL 边界；`tools/check.ps1` 已固定使用 ABI 兼容的 Release 预设。

## Docker is not found after per-user installation

The repository scripts discover the per-user Docker CLI. If needed, start Docker Desktop once and run:

```powershell
. .\tools\import-docker-environment.ps1
docker version
```

## PostgreSQL cannot bind port 5432

This machine has a Hyper-V excluded port range containing 5432. The project therefore defaults to host port 15432. Keep the container port at 5432.

Inspect exclusions with an elevated PowerShell:

```powershell
netsh interface ipv4 show excludedportrange protocol=tcp
```

## Compose reports stale credentials

PostgreSQL bootstrap environment variables only apply when its volume is first created. For a disposable development database, explicitly confirm the target project and remove only that project's volume before recreating it. Never delete an unknown or production volume.

## WSL commands show access denied inside Codex sandbox

This is a sandbox identity limitation, not proof that WSL is broken. The host audit confirmed Ubuntu 24.04 on WSL2. Run `wsl --list --verbose` in your normal PowerShell for a direct check.

## Task detail shows `Not Found` for strategy trade points

The Web task page calls the versioned endpoint:
`/api/v1/experiments/{experiment_id}/trade-points`. A stale API process can keep
port 8500 alive while serving an older route table. Check the current contract:

```powershell
$openapi = Invoke-RestMethod http://127.0.0.1:8500/api/openapi.json
$openapi.paths.PSObject.Properties.Name | Where-Object { $_ -like '*trade-points*' }
```

If the route is absent, confirm the listener belongs to this repository, stop
only that old `quant-api` process, and restart it:

```powershell
$apiConnection = Get-NetTCPConnection -LocalPort 8500 -State Listen
Get-Process -Id $apiConnection.OwningProcess | Select-Object Id,Path
Stop-Process -Id $apiConnection.OwningProcess
uv run quant-api
```

Do not delete `.local/artifacts`, reset PostgreSQL, or use a different “latest
experiment” to work around a route mismatch. The endpoint intentionally reads
the `experiment_id` attached to the current completed backtest/replay task.

## `quant-auth bootstrap-admin` appears to hang

This command intentionally prompts for the administrator password twice. It is
not a non-interactive service health check. Stop the waiting process if the
administrator already exists; restarting API/Worker does not overwrite existing
credentials. Use the login page with the original local password.
