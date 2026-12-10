[CmdletBinding()]
param(
    [ValidateSet('Auto', 'All', 'Codex', 'Claude', 'Antigravity')]
    [string]$Client = 'Auto',
    [switch]$SkipFlowCheck,
    [switch]$SkipRegister,
    [switch]$ImageOnly
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Invoke-Checked($Executable, $Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable failed (exit $LASTEXITCODE)."
    }
}

function Update-ToolPath {
    $extra = @(
        (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'),
        (Join-Path $env:USERPROFILE '.local\bin'),
        (Join-Path $env:LOCALAPPDATA 'Aside\CLI\current'),
        (Join-Path $env:LOCALAPPDATA 'Programs\ego-lite'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Ego Lite')
    )
    $paths = @(
        ($env:Path -split ';')
        ([Environment]::GetEnvironmentVariable('Path', 'Machine') -split ';')
        ([Environment]::GetEnvironmentVariable('Path', 'User') -split ';')
        $extra
    )
    $env:Path = ($paths | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique) -join ';'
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
Install-Tool 'uv.exe' 'astral-sh.uv'
if (-not $ImageOnly) {
    Install-Tool 'ffmpeg.exe' 'Gyan.FFmpeg'
    Install-Tool 'ffprobe.exe' 'Gyan.FFmpeg'
}

$hasEgo = [bool](Get-Command ego-browser -CommandType Application -ErrorAction SilentlyContinue)
$hasAside = [bool](Get-Command aside -CommandType Application -ErrorAction SilentlyContinue)

if (-not $SkipFlowCheck -and -not $hasEgo -and -not $hasAside) {
    Write-Host ''
    Write-Host '[안내] Ego Lite(ego-browser) 또는 Aside CLI(aside)가 설치되어 있지 않습니다.' -ForegroundColor Yellow
    Write-Host '  1) https://lite.ego.app/ (Ego Lite) 또는 Aside 브라우저/CLI를 설치하세요.'
    Write-Host '  2) 해당 브라우저에서 https://flow.google.com/ 에 본인 Google 계정으로 로그인하세요.'
    Write-Host '  3) Google 계정 웹 언어를 한국어로 설정한 뒤 Flow 화면에 "새 프로젝트"가 보이는지 확인하세요.'
    Write-Host '  4) PowerShell을 다시 열고 .\setup-windows.ps1 을 재실행하세요.'
    throw 'Ego Lite or Aside CLI is required for Google Flow browser automation.'
}

Push-Location $PSScriptRoot
try {
    Invoke-Checked 'uv.exe' @('sync', '--locked', '--python', '3.12')
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

    if (-not $SkipFlowCheck) {
        $docArgs = @('bridge.py', 'doctor', '--flow')
        if ($ImageOnly) { $docArgs += '--image-only' }
        Invoke-Checked $python $docArgs
    }

    if (-not $SkipRegister) {
        switch ($Client) {
            'Codex' { Invoke-Checked $python @('bridge.py', 'register-codex') }
            'Claude' { Invoke-Checked $python @('bridge.py', 'register-claude', '--include-desktop') }
            'Antigravity' { Invoke-Checked $python @('bridge.py', 'register-antigravity') }
            'All' { Invoke-Checked $python @('bridge.py', 'register-all') }
            'Auto' {
                $registeredAny = $false
                if ((Get-Command codex -CommandType Application -ErrorAction SilentlyContinue) -or (Test-Path (Join-Path $env:USERPROFILE '.codex'))) {
                    Invoke-Checked $python @('bridge.py', 'register-codex')
                    $registeredAny = $true
                }
                if ((Get-Command claude -CommandType Application -ErrorAction SilentlyContinue) -or (Test-Path (Join-Path $env:USERPROFILE '.claude.json')) -or (Test-Path (Join-Path $env:APPDATA 'Claude'))) {
                    Invoke-Checked $python @('bridge.py', 'register-claude', '--include-desktop')
                    $registeredAny = $true
                }
                if (Test-Path (Join-Path $env:USERPROFILE '.gemini\antigravity')) {
                    Invoke-Checked $python @('bridge.py', 'register-antigravity')
                    $registeredAny = $true
                }
                if (-not $registeredAny) {
                    Invoke-Checked $python @('bridge.py', 'register-codex')
                }
            }
        }
    }

    Write-Host ''
    Write-Host 'Google Flow Bridge MCP 설정이 완료되었습니다. 사용 중인 AI 앱(Codex/Claude/Antigravity)을 재시작하세요.' -ForegroundColor Green
} finally {
    Pop-Location
}
