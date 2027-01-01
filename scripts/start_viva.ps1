# Launches Browsing Assistant in Mode 1 (Dev / College Viva Mode).
# Opens the FastAPI backend (uvicorn main:app --reload) and optionally serves
# tests\mock_forms over http://127.0.0.1:5500.

param(
    [switch]$WithMockForms
)

$RootDir = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RootDir "venv\Scripts\python.exe"
$BackendDir = Join-Path $RootDir "backend"
$MockFormsDir = Join-Path $RootDir "tests\mock_forms"

if (-not (Test-Path $VenvPython)) {
    Write-Error "Virtual environment not found at $VenvPython"
    exit 1
}

Write-Host "Starting FastAPI backend at http://127.0.0.1:8000 (Swagger UI: /docs)..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$BackendDir'; & '$VenvPython' -m uvicorn main:app --reload"

if ($WithMockForms) {
    Write-Host "Starting mock forms HTTP server at http://127.0.0.1:5500/basic_form.html ..." -ForegroundColor Green
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$MockFormsDir'; & '$VenvPython' -m http.server 5500"
}
