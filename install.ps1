# Installs bridgeday together with its own Python and opens the web UI.
# Windows 10 or 11, no administrator rights needed. In PowerShell:
#
#   irm https://raw.githubusercontent.com/denizsinaci/bridgeday/main/install.ps1 | iex
#
# Everything goes into %LOCALAPPDATA%\Programs\bridgeday, plus a "bridgeday" file on the desktop
# that opens the UI again. Run this again to update. To uninstall, delete the folder and the file.
#
# For tests: BRIDGEDAY_SOURCE installs from another place, BRIDGEDAY_INSTALL_ONLY=1 does not open it.
# Keep this file in ASCII: Windows PowerShell reads a saved copy in the system's code page.

& {
    $app = Join-Path $env:LOCALAPPDATA 'Programs\bridgeday'
    $uv = Join-Path $app 'uv\uv.exe'
    $python = Join-Path $app 'venv\Scripts\python.exe'
    $source = $env:BRIDGEDAY_SOURCE
    if (-not $source) { $source = 'https://github.com/denizsinaci/bridgeday/archive/refs/heads/main.zip' }

    # Keep uv and Python inside $app: no PATH, registry or settings changes.
    $settings = @{
        UV_UNMANAGED_INSTALL       = Join-Path $app 'uv'
        UV_PYTHON_INSTALL_DIR      = Join-Path $app 'python'
        UV_PYTHON_INSTALL_BIN      = '0'
        UV_PYTHON_INSTALL_REGISTRY = '0'
        UV_NO_CONFIG               = '1'
        UV_NO_CACHE                = '1'
    }
    $before = @{}
    foreach ($name in $settings.Keys) {
        $before[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $settings[$name])
    }

    try {
        Write-Host 'Installing bridgeday. This takes a minute or two the first time.'

        if (-not (Test-Path $uv)) {
            # In its own process, because the uv installer needs a script execution policy.
            powershell -NoProfile -ExecutionPolicy Bypass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
            if (-not (Test-Path $uv)) { throw 'bridgeday: uv could not be downloaded. Check your internet connection and try again.' }
        }
        if (-not (Test-Path $python)) {
            & $uv venv --clear --managed-python --python 3.13 (Join-Path $app 'venv')
            if ($LASTEXITCODE -ne 0) { throw 'bridgeday: Python could not be installed. The reason is shown above.' }
        }
        & $uv pip install --python $python --upgrade --reinstall-package bridgeday "bridgeday @ $source"
        if ($LASTEXITCODE -ne 0) { throw 'bridgeday: the installation failed. If bridgeday is open, close it and try again.' }
    }
    finally {
        foreach ($name in $settings.Keys) {
            if ($null -eq $before[$name]) { Remove-Item "Env:$name" }
            else { [Environment]::SetEnvironmentVariable($name, $before[$name]) }
        }
    }

    # The path is written as %LOCALAPPDATA% so that the file works with any user name.
    $launcher = Join-Path ([Environment]::GetFolderPath('Desktop')) 'bridgeday.cmd'
    Set-Content -Path $launcher -Encoding Ascii -Value @(
        '@echo off'
        'title bridgeday'
        '"%LOCALAPPDATA%\Programs\bridgeday\venv\Scripts\python.exe" -I -m bridgeday.cli ui %*'
        'if errorlevel 1 pause'
    )

    Write-Host ''
    Write-Host 'bridgeday is installed. Next time, double-click "bridgeday" on your desktop.'
    if (-not $env:BRIDGEDAY_INSTALL_ONLY) { & $python -I -m bridgeday.cli ui }
}
