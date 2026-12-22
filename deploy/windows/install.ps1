$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  throw "Docker Desktop is not installed or docker.exe is not on PATH."
}
docker info | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Docker Desktop is not running." }

if (-not (Test-Path ".env.windows")) {
  Copy-Item ".env.windows.example" ".env.windows"
  function New-Secret([int]$Bytes) {
    $b = New-Object byte[] $Bytes
    [Security.Cryptography.RandomNumberGenerator]::Fill($b)
    return [Convert]::ToHexString($b).ToLowerInvariant()
  }
  $text = Get-Content ".env.windows" -Raw
  $text = $text -replace '(?m)^POSTGRES_PASSWORD=$',("POSTGRES_PASSWORD=" + (New-Secret 32))
  $text = $text -replace '(?m)^POSTGRES_RUNTIME_PASSWORD=$',("POSTGRES_RUNTIME_PASSWORD=" + (New-Secret 32))
  $text = $text -replace '(?m)^DJANGO_SECRET_KEY=$',("DJANGO_SECRET_KEY=" + (New-Secret 48))
  $text = $text -replace '(?m)^JWT_SIGNING_KEY=$',("JWT_SIGNING_KEY=" + (New-Secret 48))
  [IO.File]::WriteAllText((Join-Path $PSScriptRoot ".env.windows"), $text)
}

docker compose --env-file .env.windows -f docker-compose.windows.yml config --quiet
docker compose --env-file .env.windows -f docker-compose.windows.yml up -d --build --wait --wait-timeout 300
if ($LASTEXITCODE -ne 0) { throw "ZenPOS failed to start. Run .\status.ps1 for diagnostics." }

Write-Host ""
Write-Host "ZenPOS Windows pilot is running at http://localhost:8090"
Write-Host "Database data is stored in the Docker volume zenpos-windows_zenpos_windows_pgdata."
Write-Host "Do not use 'docker compose down -v'."
