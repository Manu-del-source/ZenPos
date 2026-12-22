$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$backupDir = Join-Path $PSScriptRoot "backups"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$out = Join-Path $backupDir "zenpos-$stamp.dump"
$containerDump = "/tmp/zenpos-$stamp.dump"

try {
  docker compose --env-file .env.windows -f docker-compose.windows.yml exec -T db pg_dump -U zenpos -d zenpos -Fc -f $containerDump
  if ($LASTEXITCODE -ne 0) { throw "pg_dump failed." }
  docker compose --env-file .env.windows -f docker-compose.windows.yml cp "db:$containerDump" "$out"
  if ($LASTEXITCODE -ne 0) { throw "Copying the backup from PostgreSQL failed." }
  if (-not (Test-Path $out) -or (Get-Item $out).Length -eq 0) { throw "Backup file is missing or empty." }
  docker compose --env-file .env.windows -f docker-compose.windows.yml exec -T db pg_restore --list $containerDump | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "Backup validation failed." }
  Write-Host "Backup created and validated: $out"
  Write-Host "Copy it to a separate encrypted drive/location before relying on it."
} finally {
  docker compose --env-file .env.windows -f docker-compose.windows.yml exec -T db rm -f $containerDump 2>$null | Out-Null
}
