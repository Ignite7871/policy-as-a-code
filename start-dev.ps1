# Development: backend with auto-reload on :8000, frontend with hot reload on :5173
$root = $PSScriptRoot
Start-Process powershell -ArgumentList '-NoExit', '-Command', "cd '$root\backend'; uv run uvicorn app.main:app --reload --port 8000"
Start-Process powershell -ArgumentList '-NoExit', '-Command', "cd '$root\frontend'; if (-not (Test-Path node_modules)) { npm install }; npm run dev"
Write-Host 'Backend  http://localhost:8000/docs'
Write-Host 'Frontend http://localhost:5173'
