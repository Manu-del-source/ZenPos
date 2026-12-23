# Exercise the exact published executable on a fresh path, with no developer
# tools on PATH; simulate the reported NUL-byte damage, then repair in place.
param([Parameter(Mandatory=$true)][string]$Package)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$Package = (Resolve-Path -LiteralPath $Package).Path
$installer = Join-Path $Package 'ZenPOS-Setup.exe'
$expected = ((Get-Content (Join-Path $Package 'SHA256SUMS') -Raw).Trim() -split '\s+')[0]
if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash -ne $expected) { throw 'Installer SHA256 mismatch' }
$root = Join-Path $env:RUNNER_TEMP ("ZenPOS acceptance " + [guid]::NewGuid().ToString('N').Substring(0,8))
$installed = Join-Path $root 'Program Files ZenPOS'
$unicodeInstalled = Join-Path $root ('Program Caf' + [char]0x00e9)
$profile = Join-Path $root 'LocalAppData'
$data = Join-Path $profile 'ZenPOS-Desktop'
$smoke = Join-Path $PSScriptRoot 'smoke.py'
$oldPath = $env:PATH
$oldLocal = $env:LOCALAPPDATA
New-Item -ItemType Directory -Path $profile -Force | Out-Null
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
$env:LOCALAPPDATA = $profile
try {
    function Install-ZenPOS {
        # NSIS requires the unquoted /D= argument last, including spaces.
        $p = Start-Process -FilePath $installer -ArgumentList "/S /D=$installed" -Wait -PassThru
        if ($p.ExitCode -ne 0) {
            $log = Join-Path $env:TEMP 'ZenPOS-Setup-check.log'
            if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log }
            throw "Installer failed: $($p.ExitCode)"
        }
    }
    function Verify-ZenPOS {
        & "$installed\resources\runtime\python.exe" -I -B "$installed\verify_bundle.py" verify $installed
        if ($LASTEXITCODE -ne 0) { throw 'Installed file integrity check failed' }
    }
    function Test-ZenPOS {
        & "$installed\resources\runtime\python.exe" -I -B -u $smoke $installed $data
        if ($LASTEXITCODE -ne 0) { throw 'Installed service smoke failed' }
    }
    # PostgreSQL 16 on Windows cannot reliably bootstrap from Unicode paths.
    # Exercise the actual installer rejection, then the full supported path.
    $log = Join-Path $env:TEMP 'ZenPOS-Setup-check.log'
    Remove-Item -LiteralPath $log -ErrorAction SilentlyContinue
    $rejected = Start-Process -FilePath $installer -ArgumentList "/S /D=$unicodeInstalled" -Wait -PassThru
    if ($rejected.ExitCode -eq 0) { throw 'Installer accepted unsupported Unicode path' }
    if (!(Test-Path -LiteralPath $log) -or (Get-Content -LiteralPath $log -Raw) -notmatch 'ASCII-only installation folder') {
        throw 'Installer did not report the expected Unicode path rejection'
    }
    if ((Test-Path -LiteralPath $unicodeInstalled) -or (Test-Path -LiteralPath $data)) {
        throw 'Rejected install created application or business data'
    }
    Write-Host 'Unsupported Unicode path rejected before installation'
    Install-ZenPOS
    Verify-ZenPOS
    Test-ZenPOS
    $configHash = (Get-FileHash -LiteralPath (Join-Path $data '.env')).Hash
    $dumps = @(Get-ChildItem -LiteralPath (Join-Path $data 'backups') -Filter '*.dump')
    if ($dumps.Count -lt 1) { throw 'Expected backup from initial smoke' }
    $damaged = Join-Path $installed 'resources\server\vendor\dotenv\__init__.py'
    [IO.File]::WriteAllBytes($damaged, [byte[]](0, 0, 0, 0))
    & "$installed\resources\runtime\python.exe" -I -B "$installed\verify_bundle.py" verify $installed
    if ($LASTEXITCODE -eq 0) { throw 'Integrity check accepted intentionally corrupted Python file' }
    Install-ZenPOS
    Verify-ZenPOS
    if ((Get-FileHash -LiteralPath (Join-Path $data '.env')).Hash -ne $configHash) { throw 'Repair altered business configuration' }
    foreach ($dump in $dumps) {
        if (!(Test-Path -LiteralPath $dump.FullName -PathType Leaf)) { throw 'Repair removed database backup' }
    }
    Test-ZenPOS # existing DB must still authenticate; smoke does not recreate operator
    Verify-ZenPOS
    Write-Host 'Fresh install, corruption detection, repair, data preservation, login, backup, restore and restart passed.'
} finally {
    $env:PATH = $oldPath
    $env:LOCALAPPDATA = $oldLocal
}
