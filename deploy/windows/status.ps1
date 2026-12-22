$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
docker compose --env-file .env.windows -f docker-compose.windows.yml ps
docker compose --env-file .env.windows -f docker-compose.windows.yml logs --tail 80 api web
