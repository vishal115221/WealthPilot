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
$AuthBase = "http://127.0.0.1:8000"
$LoginUrl = "$AuthBase/auth/login"

# Reuse a healthy auth server. If one is not running, start it and let its
# startup validation open the official Kite login page when required.
$AuthHealth = $null
try { $AuthHealth = Invoke-RestMethod "$AuthBase/health" -TimeoutSec 2 } catch {}
if (-not $AuthHealth -or $AuthHealth.status -ne "running") {
    Start-Process -FilePath $Python -ArgumentList @("-m", "brokers.zerodha.auth_server") -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir "zerodha-auth.out.log") -RedirectStandardError (Join-Path $LogDir "zerodha-auth.err.log")
}

Write-Host "Waiting for local Zerodha authentication service..."
$Deadline = (Get-Date).AddSeconds(45)
do {
    Start-Sleep -Seconds 2
    try { $AuthHealth = Invoke-RestMethod "$AuthBase/health" -TimeoutSec 2 } catch { $AuthHealth = $null }
} until (($AuthHealth -and $AuthHealth.status -eq "running") -or (Get-Date) -gt $Deadline)

if (-not $AuthHealth -or $AuthHealth.status -ne "running") {
    throw "Zerodha auth service did not start. Check logs\zerodha-auth.err.log."
}

# IMPORTANT: the auth server may already have been running before this
# launcher. In that case its startup browser prompt has already happened
# (possibly while a valid token existed). Explicitly check the session here
# and open the official login route once when the token is missing/expired.
$Auth = $null
try { $Auth = Invoke-RestMethod "$AuthBase/auth/status" -TimeoutSec 10 } catch {}
if (-not $Auth -or -not $Auth.authenticated) {
    Write-Warning "Zerodha session is missing or expired. Opening official Kite login..."
    Write-Host "Complete Zerodha login and 2FA in the browser. The launcher will wait for session validation."
    Start-Process $LoginUrl
}

Write-Host "Waiting for a valid Zerodha Kite session..."
while ($true) {
    try {
        $Auth = Invoke-RestMethod "$AuthBase/auth/status" -TimeoutSec 10
        if ($Auth.authenticated) {
            Write-Host "Kite session valid for user $($Auth.user_id). Starting Paper workers."
            break
        }
    } catch {
        Write-Warning "Could not validate Kite session yet: $($_.Exception.Message)"
    }
    Start-Sleep -Seconds 5
}

# Worker locks prevent accidental duplicate instances. Workers remain PAPER-only.
Start-Process -FilePath $Python -ArgumentList @("-m", "paper_trading.monitor_worker", "--enable", "--interval", "15") -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir "monitor.out.log") -RedirectStandardError (Join-Path $LogDir "monitor.err.log")
Start-Process -FilePath $Python -ArgumentList @("-m", "scanner.fno_worker", "--enable", "--interval", "300") -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogDir "fno.out.log") -RedirectStandardError (Join-Path $LogDir "fno.err.log")

Write-Host "WealthPilot Paper workers launched. Check logs\monitor.*.log and logs\fno.*.log to confirm healthy cycles."
