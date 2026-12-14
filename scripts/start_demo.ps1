$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

# Clear stale terminal/IDE-injected env vars so root .env is always authoritative.
foreach ($envPath in @(".\backend\.env", ".\.env")) {
    if (Test-Path $envPath) {
        Get-Content $envPath | ForEach-Object {
            if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=') {
                $varName = $matches[1]
                if (Test-Path "Env:$varName") {
                    Remove-Item "Env:$varName" -ErrorAction SilentlyContinue
                }
            }
        }
    }
}

Write-Host "Starting Real-Time Voice Agent Demo Server at http://127.0.0.1:8000 ..." -ForegroundColor Cyan
& .\venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
