$ErrorActionPreference = 'Stop'

function Invoke-Checked($Executable, $Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable failed (exit $LASTEXITCODE)."
    }
}

function Update-ToolPath {
    $paths = @(
        ($env:Path -split ';')
        ([Environment]::GetEnvironmentVariable('Path', 'Machine') -split ';')
        ([Environment]::GetEnvironmentVariable('Path', 'User') -split ';')
        (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links')
    )
    $env:Path = ($paths | Where-Object { $_ } | Select-Object -Unique) -join ';'
}

function Install-Tool($Command, $Package) {
    if (Get-Command $Command -CommandType Application -ErrorAction SilentlyContinue) { return }
    if (-not (Get-Command winget.exe -CommandType Application -ErrorAction SilentlyContinue)) {
        throw "Install $Command or enable WinGet (App Installer), then run setup again."
    }
    Invoke-Checked 'winget.exe' @('install', '--exact', '--id', $Package, '--source', 'winget', '--accept-source-agreements', '--accept-package-agreements')
    Update-ToolPath
    if (-not (Get-Command $Command -CommandType Application -ErrorAction SilentlyContinue)) {
        throw "$Command is unavailable. Open a fresh PowerShell window and run setup again."
    }
}

Update-ToolPath
if (-not (Get-Command ego-browser -CommandType Application -ErrorAction SilentlyContinue)) {
    throw 'Install Ego Lite from https://lite.ego.app/, finish onboarding, then reopen PowerShell.'
}
Install-Tool 'uv.exe' 'astral-sh.uv'
Install-Tool 'ffmpeg.exe' 'Gyan.FFmpeg'
Install-Tool 'ffprobe.exe' 'Gyan.FFmpeg'

Push-Location $PSScriptRoot
try {
    Invoke-Checked 'uv.exe' @('sync', '--locked', '--python', '3.12')
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    Invoke-Checked $python @('bridge.py', 'doctor', '--flow')
    Invoke-Checked $python @('bridge.py', 'register-codex')
    Write-Host 'Google Flow MCP is registered. Restart Codex and start a new chat.'
} finally {
    Pop-Location
}
