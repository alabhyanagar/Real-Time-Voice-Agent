$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if (Test-Path Env:DEBUG) {
    Remove-Item Env:DEBUG -ErrorAction SilentlyContinue
}

Write-Host "Starting Real-Time Voice Agent Demo Server at http://127.0.0.1:8000 ..." -ForegroundColor Cyan
& .\venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
