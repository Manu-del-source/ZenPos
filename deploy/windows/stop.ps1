$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
# Stop containers without deleting the persistent database volume.
docker compose --env-file .env.windows -f docker-compose.windows.yml stop
