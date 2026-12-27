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
    function Repair-WithTransientStageLock {
        # A directory handle without FILE_SHARE_DELETE prevents a rename.
        # Hold the staged folder until setup reports a real Win32 move error,
        # then release it and require the same installation attempt to succeed.
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public static class ZenPOSDirectoryLock {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern SafeFileHandle CreateFile(string path, uint access,
        uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
}
'@
        $log = Join-Path $env:TEMP 'ZenPOS-Setup-swap.log'
        Remove-Item -LiteralPath $log -ErrorAction SilentlyContinue
        $process = Start-Process -FilePath $installer -ArgumentList "/S /D=$installed" -PassThru
        $handle = $null
        $observed = $false
        try {
            $deadline = [DateTime]::UtcNow.AddMinutes(5)
            while (!$process.HasExited -and [DateTime]::UtcNow -lt $deadline) {
                $lines = Get-Content -LiteralPath $log -ErrorAction SilentlyContinue
                $line = $lines | Where-Object { $_ -like 'Stage=*' } | Select-Object -First 1
                if ($line) {
                    $stage = $line.Substring(6)
                    # FILE_LIST_DIRECTORY; FILE_SHARE_READ|WRITE (not DELETE);
                    # OPEN_EXISTING; FILE_FLAG_BACKUP_SEMANTICS (directory).
                    $candidate = [ZenPOSDirectoryLock]::CreateFile($stage, 1, 3, [IntPtr]::Zero, 3, 0x02000000, [IntPtr]::Zero)
                    if (!$candidate.IsInvalid) { $handle = $candidate; break }
                    $candidate.Dispose()
                }
                Start-Sleep -Milliseconds 100
            }
            if (!$handle) { throw 'Could not acquire transient stage directory lock' }
            $deadline = [DateTime]::UtcNow.AddMinutes(5)
            while (!$process.HasExited -and [DateTime]::UtcNow -lt $deadline) {
                $raw = Get-Content -LiteralPath $log -Raw -ErrorAction SilentlyContinue
                if ($raw -match 'Promote staged program failed: Win32 error (5|32|33|1224) ') {
                    $observed = $true
                    break
                }
                Start-Sleep -Milliseconds 100
            }
        } finally {
            if ($handle) { $handle.Dispose() }
            # Let setup finish/rollback normally after releasing the lock.
            if (!$process.WaitForExit(120000)) { throw 'Installer did not finish after lock release' }
        }
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log }
        if (!$observed) { throw 'Installer was not observed retrying the locked stage promotion' }
        if ($process.ExitCode -ne 0) { throw "Repair failed after transient lock release: $($process.ExitCode)" }
        Write-Host 'Repair recovered from a real Windows directory sharing violation.'
    }
    function Verify-ZenPOS {
        foreach ($file in @('ZenPOS.exe','resources\app\main.cjs','resources\app\package.json','Operator-ZenPOS.bat')) {
            if (!(Test-Path -LiteralPath (Join-Path $installed $file) -PathType Leaf)) { throw "Missing launcher component $file" }
        }
        $shell = New-Object -ComObject WScript.Shell
        $desktop = [Environment]::GetFolderPath('DesktopDirectory')
        $programs = [Environment]::GetFolderPath('Programs')
        foreach ($link in @("$desktop\ZenPOS Desktop.lnk", "$programs\ZenPOS\ZenPOS Desktop.lnk")) {
            if (!(Test-Path -LiteralPath $link) -or $shell.CreateShortcut($link).TargetPath -ne "$installed\ZenPOS.exe") {
                throw "Missing or invalid ZenPOS shortcut $link"
            }
        }
        if (!(Test-Path -LiteralPath "$installed\resources\app\preload.cjs")) { throw 'Missing printer preload' }
        & "$installed\resources\runtime\python.exe" -I -B "$installed\resources\usb\print_job.py" --self-test
        if ($LASTEXITCODE -ne 0) { throw 'USB print helper failed' }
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
    Repair-WithTransientStageLock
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
