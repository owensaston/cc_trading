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

Run through `tools/check.ps1`. It fixes `VCPKG_DOWNLOADS` and the binary cache under `.tools`.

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
