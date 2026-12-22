$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
docker compose --env-file .env.windows -f docker-compose.windows.yml up -d --wait --wait-timeout 300
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Start-Process "http://localhost:8090"
