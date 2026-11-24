$ErrorActionPreference = "Stop"

# Start from the repository root, regardless of the caller's working directory.
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "WealthPilot virtualenv not found at $Python. Create .venv and install requirements first."
}

$LogDir = Join-Path $RepoRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# Start the loopback-only Kite auth server if it is not already responding.
$AuthHealth = $null
try { $AuthHealth = Invoke-RestMethod "http://127.0.0.1:8000/health" -TimeoutSec 2 } catch {}
if (-not $AuthHealth) {
    Start-Process -FilePath $Python -ArgumentList @("-m", "brokers.zerodha.auth_server") -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir "zerodha-auth.out.log") -RedirectStandardError (Join-Path $LogDir "zerodha-auth.err.log")
}

Write-Host "Waiting for local Zerodha authentication service..."
$Deadline = (Get-Date).AddSeconds(45)
do {
    Start-Sleep -Seconds 2
    try { $AuthHealth = Invoke-RestMethod "http://127.0.0.1:8000/health" -TimeoutSec 2 } catch { $AuthHealth = $null }
} until ($AuthHealth -or (Get-Date) -gt $Deadline)

if (-not $AuthHealth) {
    throw "Zerodha auth service did not start. Check logs\zerodha-auth.err.log."
}

Write-Host "Waiting for Zerodha Kite login. Complete login in the browser if prompted."
while ($true) {
    try {
        $Auth = Invoke-RestMethod "http://127.0.0.1:8000/auth/status" -TimeoutSec 5
        if ($Auth.authenticated) {
            Write-Host "Kite session valid for user $($Auth.user_id). Starting Paper workers."
            break
        }
    } catch {}
    Start-Sleep -Seconds 5
}

# Worker locks prevent accidental duplicate instances. Workers remain PAPER-only.
Start-Process -FilePath $Python -ArgumentList @("-m", "paper_trading.monitor_worker", "--enable", "--interval", "15") -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir "monitor.out.log") -RedirectStandardError (Join-Path $LogDir "monitor.err.log")
Start-Process -FilePath $Python -ArgumentList @("-m", "scanner.fno_worker", "--enable", "--interval", "300") -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir "fno.out.log") -RedirectStandardError (Join-Path $LogDir "fno.err.log")

Write-Host "WealthPilot Paper workers started. Logs are in $LogDir."
