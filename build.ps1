<#
.SYNOPSIS
  Build Windowseat on this PC: dist\Windowseat-Setup.exe

.EXAMPLE
  .\build.ps1                  # test, build the app folder, pack Setup.exe
  .\build.ps1 -InstallTools    # first time: install Python, Git, uv and Inno Setup with winget
  .\build.ps1 -Try             # no build: run the app from source to try it
  .\build.ps1 -SkipTests       # faster rebuild

  If scripts are blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
#>
param(
    [switch]$InstallTools,
    [switch]$Try,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host "`n$text" -ForegroundColor Red; exit 1 }
function Run {
    # Run a native command and stop on failure (PowerShell does not by itself).
    & $args[0] $args[1..($args.Count - 1)]
    if ($LASTEXITCODE) { Fail "Failed: $($args -join ' ')" }
}
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

# --- tools ---------------------------------------------------------------------------------------

if ($InstallTools) {
    Step "Installing tools with winget"
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "winget not found. Install 'App Installer' from the Microsoft Store, or install the tools by hand."
    }
    foreach ($id in "Python.Python.3.13", "Git.Git", "astral-sh.uv", "JRSoftware.InnoSetup") {
        Write-Host "  $id"
        winget install -e --id $id --accept-package-agreements --accept-source-agreements --silent
        # Exit codes for "already installed" vary; checked below instead.
    }
    Refresh-Path
}

Step "Checking tools"
$python = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.13 -c "pass" 2>$null
    if (-not $LASTEXITCODE) { $python = @("py", "-3.13") }
}
if (-not $python) { Fail "Python 3.13 not found. Run: .\build.ps1 -InstallTools  (then open a new PowerShell)" }
Write-Host "  Python 3.13  ok"

if (-not $Try) {
    foreach ($tool in "uv", "uvx") {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            Fail "$tool not found. Run: .\build.ps1 -InstallTools  (then open a new PowerShell)"
        }
    }
    Write-Host "  uv           ok"
    $iscc = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { Fail "Inno Setup 6 not found. Run: .\build.ps1 -InstallTools" }
    Write-Host "  Inno Setup   ok"
}

# --- Python environment --------------------------------------------------------------------------

Step "Python environment (.venv)"
if (-not (Test-Path .venv\Scripts\python.exe)) {
    Run $python[0] $python[1] -m venv .venv
}
$py = (Resolve-Path .venv\Scripts\python.exe).Path
Run $py -m pip install --quiet --upgrade pip
Run $py -m pip install --quiet -e ".[all,dev]"

if ($Try) {
    Step "Starting Windowseat from source (close it from the tray icon: Quit)"
    Run $py -c "from windowseat.ui.app import main; raise SystemExit(main())"
    exit 0
}

if (-not $SkipTests) {
    Step "Tests"
    Run $py -m pytest -q
}

# --- build ---------------------------------------------------------------------------------------

Step "Building the app folder (PyInstaller, a few minutes)"
Get-Process WindowseatApp, windowseat -ErrorAction SilentlyContinue | Stop-Process -Force
Run $py installer\build.py

Step "Adding uv (sets up Windows-MCP on first use)"
New-Item -ItemType Directory -Force dist\windowseat\uv | Out-Null
Copy-Item (Get-Command uv).Source, (Get-Command uvx).Source dist\windowseat\uv\ -Force

Step "Checking the programs start"
Run dist\windowseat\windowseat.exe --help | Out-Null

Step "Packing Setup.exe (Inno Setup)"
$version = (& $py -c "import windowseat; print(windowseat.__version__)").Trim()
Run $iscc "/Q" "/DAppVersion=$version" installer\windowseat.iss

$setup = Get-Item dist\Windowseat-Setup.exe
Write-Host ("`nDone: {0}  ({1:N0} MB)" -f $setup.FullName, ($setup.Length / 1MB)) -ForegroundColor Green
Write-Host "Run it to install. Later updates: git pull, then .\build.ps1 -SkipTests"
