# Restore only into a disposable isolated Postgres instance. No production mounts.
param([string]$Dump)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (!$Dump) { $Dump = (Get-ChildItem ./backups/*.dump | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName }
if (!$Dump) { throw 'Create a backup first.' }
$Dump = (Resolve-Path -LiteralPath $Dump).Path
$image = docker compose --env-file .env.windows -f docker-compose.windows.yml config --images db
if ($LASTEXITCODE -ne 0 -or !$image) { throw 'Local PostgreSQL image not found.' }
$name = 'zenpos-check-' + [Guid]::NewGuid().ToString('N')
docker run --pull never --network none --name $name -d -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER=zenpos -e POSTGRES_DB=zenpos $image | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Unable to start verification database.' }
try {
  for ($i=0; $i -lt 60; $i++) {
    docker exec $name pg_isready -h 127.0.0.1 -U zenpos -d zenpos | Out-Null
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep 1
  }
  if ($LASTEXITCODE -ne 0) { throw 'Verification database did not start.' }
  docker cp "$Dump" "${name}:/tmp/check.dump"
  if ($LASTEXITCODE -ne 0) { throw 'Backup copy failed.' }
  docker exec $name pg_restore --no-owner --no-acl --exit-on-error -U zenpos -d zenpos /tmp/check.dump
  if ($LASTEXITCODE -ne 0) { throw 'Restore failed.' }
  docker exec $name psql -U zenpos -d zenpos -v ON_ERROR_STOP=1 -c 'SELECT count(*) AS migrations FROM django_migrations; SELECT count(*) AS sales FROM sales_sale;'
  if ($LASTEXITCODE -ne 0) { throw 'Missing ZenPOS tables.' }
  Write-Host 'Test restore succeeded. Live database was untouched.'
} finally {
  docker rm -fv $name | Out-Null
}
