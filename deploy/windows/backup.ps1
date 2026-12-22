$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$backupDir = Join-Path $PSScriptRoot "backups"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$out = Join-Path $backupDir "zenpos-$stamp.dump"

docker compose --env-file .env.windows -f docker-compose.windows.yml exec -T db pg_dump -U zenpos -d zenpos -Fc | Set-Content -Encoding Byte -Path $out
if ($LASTEXITCODE -ne 0) {
  Remove-Item $out -ErrorAction SilentlyContinue
  throw "Backup failed."
}
if ((Get-Item $out).Length -eq 0) { throw "Backup file is empty." }
Write-Host "Backup created: $out"
Write-Host "Copy this file to a separate encrypted drive/location before relying on it."
