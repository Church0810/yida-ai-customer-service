$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Project Python environment not found. Follow README.md to install dependencies.'
}

Push-Location $projectRoot
try {
    & $pythonPath -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8010
    if ($LASTEXITCODE -ne 0) { throw 'Backend exited with an error.' }
}
finally {
    Pop-Location
}
