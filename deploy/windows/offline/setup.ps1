$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$target = Join-Path $env:LOCALAPPDATA 'ZenPOS'
if (Test-Path $target) { throw "Existing installation at $target. Use start.ps1 or diagnose it before retrying." }
$platform = docker info --format '{{.OSType}}/{{.Architecture}}'
if ($LASTEXITCODE -ne 0 -or $platform -notin 'linux/x86_64','linux/amd64') {
  throw 'Start Docker Desktop with Linux containers on an x64 PC first.'
}
$existing = docker volume ls --format '{{.Name}}'
if ($LASTEXITCODE -ne 0 -or $existing -contains 'zenpos-windows_zenpos_windows_pgdata') {
  throw 'Cannot confirm a fresh database. Preserve existing installations and credentials.'
}
$files = @('verify-restore.ps1','schedule.ps1','windows.env.example','install.ps1','start.ps1','stop.ps1','status.ps1','backup.ps1','nginx.windows.conf','docker-compose.windows.yml')
$hashes = @{}
foreach ($line in (Get-Content SHA256SUMS)) {
  if ($line -notmatch '^([a-f0-9]{64})  (.+)$') { throw 'Invalid checksum manifest' }
  $hashes[$Matches[2]] = $Matches[1]
}
foreach ($file in (@('images.tar') + @($files | ForEach-Object { "App/$_" }))) {
  if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $hashes[$file]) {
    throw "Damaged or missing file $file. Copy the original kit again."
  }
}
docker image load --input images.tar
if ($LASTEXITCODE -ne 0) { throw 'Image import failed. Check disk space.' }
New-Item -ItemType Directory -Path $target | Out-Null
foreach ($file in $files) { Copy-Item -LiteralPath "App/$file" -Destination $target }
Rename-Item -LiteralPath "$target/windows.env.example" -NewName '.env.windows.example'
foreach ($action in 'Start','Stop','Backup','Status','Verify-Restore','Schedule') {
  $cmd = "@echo off`r`npowershell.exe -NoProfile -ExecutionPolicy Bypass -File `"%~dp0$action.ps1`"`r`npause"
  Set-Content -Encoding Ascii -Path "$target/$action-ZenPOS.bat" -Value $cmd
}
Write-Host "Installed files at $target. Retry install.ps1 there if startup fails."
& "$target/install.ps1"
for ($i=1; $i -le 15; $i++) {
  try {
    Invoke-WebRequest -UseBasicParsing -Uri 'http://localhost:8090/healthz/' -TimeoutSec 5 | Out-Null
    break
  } catch {
    if ($i -eq 15) { throw }
    Start-Sleep 2
  }
}
Write-Host 'Local API responded. Follow OFFLINE.md to create the platform operator.'
