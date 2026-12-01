# Build the frontend and serve the whole app from the backend at http://localhost:8000
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot\frontend
if (-not (Test-Path node_modules)) { npm install }
npm run build
Pop-Location
Push-Location $PSScriptRoot\backend
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
Pop-Location
