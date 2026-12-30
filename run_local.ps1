$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RootDir

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "[setup] Created .env from .env.example" -ForegroundColor Cyan
}

if (-not (Test-Path "backend\.venv")) {
    Write-Host "[setup] Creating Python virtual environment..." -ForegroundColor Cyan
    python -m venv backend\.venv
}

Write-Host "[setup] Installing backend dependencies..." -ForegroundColor Cyan
& "$RootDir\backend\.venv\Scripts\python.exe" -m pip install --upgrade pip
& "$RootDir\backend\.venv\Scripts\pip.exe" install -r "$RootDir\backend\requirements.txt"

if (-not (Test-Path "frontend\node_modules")) {
    Write-Host "[setup] Installing frontend dependencies..." -ForegroundColor Cyan
    Push-Location "$RootDir\frontend"
    npm install
    Pop-Location
}

Write-Host "[run] Starting Backend (http://localhost:8000) and Frontend (http://localhost:5173)..." -ForegroundColor Green
$backendProc = Start-Process -FilePath "$RootDir\backend\.venv\Scripts\uvicorn.exe" `
    -ArgumentList "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload" `
    -WorkingDirectory "$RootDir\backend" -PassThru -NoNewWindow

try {
    Push-Location "$RootDir\frontend"
    npm run dev -- --host 0.0.0.0 --port 5173
}
finally {
    if ($backendProc -and -not $backendProc.HasExited) {
        Stop-Process -Id $backendProc.Id -Force
    }
    Pop-Location -ErrorAction SilentlyContinue
}
