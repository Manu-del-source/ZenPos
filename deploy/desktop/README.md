# ZenPOS Desktop — standalone pilot

Native single-computer edition for Windows x64 and desktop Linux x86-64.
The package contains Electron, a portable Python runtime, Django/Waitress,
the built React application and PostgreSQL 16. There is no Docker, WSL,
Git, Python or Node installation required on the till. Builds download
dependencies on GitHub Actions; the installed application starts locally.

## Check the updated cashier screen

Sign in with a staff account assigned to a branch, department and till.
Confirm that Current sale shows the cashier and connection status without
the location labels. Staff without a fixed assignment can still select a
branch and department. Use a test till to check that the completed sale is
recorded against the correct location and cashier in sales history.

Scan the same barcode twice and confirm a quantity of two. Press F2 to hold
the basket and F5 to recall it. After a test payment, scan the next item
while the change notice is visible. Check that the item remains in the new
basket after the notice disappears. Verify the physical receipt separately.

## First inventory test

Use a test business and branch. Desktop has a separate local database.
Your Docker users, products and Tailscale address stay with the Docker
installation. Use a keyboard or USB scanner that types into the focused
field for this test. A phone cannot reach the desktop loopback address.

In Scan workspace, choose your branch and use Lookup with a keyboard
or a USB barcode reader configured to send Enter. Ready to scan means
the input has focus. No phone pairing is required. A lookup leaves stock
unchanged. Recent lookups clear when switching branch or leaving the page.

1. Open Inventory → Scan to inventory. Type a new barcode with a leading
   zero and press Enter. Choose Enter details manually, check the linked
   barcode, and save a test product with two opening units.
2. Scan it again. Check the branch, product and two units on hand.
   Leave without recording stock. A lookup alone must preserve the quantity.
3. Try another unknown code and choose Look up product details. Check the
   suggested name if available. External sources may need connectivity.
   Cancel and verify that no new item was saved.
4. Scan the first code at checkout. Verify one matching line and its price.
   Remove it before leaving the test till.

Install the manufacturer's Windows driver for your ESC/POS USB receipt
printer. With no printer saved, the first sale or closing review looks for
one recognizable USB or DOT4 receipt queue. ZenPOS remembers this choice
per till. It defaults to 80 mm unless the device name indicates 58 mm.
The Windows spooler can report a disconnected printer as ready. Submission
does not guarantee paper output.

Before opening the till, visit Settings → Receipt printer settings. Select
the branch and till, check the detected name and width, then use Test print
and Save. If several printers match or the queue has a generic name, choose
USB thermal printer → Find printers and select the correct ESC/POS device.
Never select a label or office printer. No separate bridge or QZ Tray is
needed. A saved printer is never silently replaced. If printing fails, check
the cable, paper, Windows queue and receipt history before retrying.
Never repeat payment to obtain a receipt. Use the full Windows installer
when upgrading from a version without native automatic detection.

## Windows

### Compatibility and USB installation

The x64 installer targets Windows 10 version 1809/build 17763 and newer
(including LTSC 2019/2021 and Windows 10 22H2) and Windows 11 x64. This is
the minimum **target**, not a claim of physical-machine certification. Use
an updated OS, preferably Windows 11 or Windows 10 22H2 with ESU / supported
LTSC. Windows 10 Home/Pro ordinary servicing ended on 14 October 2025.
Windows 7, 8, 8.1 and 32-bit Windows are not supported; ARM64 is not a tested
target. PostgreSQL 16 on Windows has a [known UTF-8 bootstrap issue with non-ASCII paths](https://www.postgresql.org/message-id/642665.1738684548%40sss.pgh.pa.us).
Use an ASCII-only Windows profile and installation/data folder path (spaces
are fine). Check `$env:LOCALAPPDATA` in PowerShell. If the profile path
contains accented/non-Latin characters, create a dedicated standard Windows
till account with an ASCII-only name before onboarding a new business.
Do not rename or move an existing user profile or database; arrange a tested
backup/restore migration with the operator instead. Unicode business names,
product names and sale data are still supported by the UTF-8 database. Do not downgrade Electron or PostgreSQL to obsolete releases.

Before travelling to the client, ask them to run `winver` and check Settings >
System > About > System type: **64-bit operating system, x64-based processor**.
For a single-till pilot we recommend at least 4 GB RAM (8 GB preferred),
5 GB free on the local disk for installation/repair, and additional space
for business data and rotating backups. These are practical recommendations,
not measured performance guarantees for all devices.

Download only `ZenPOS-Desktop-Windows-x64` from a successful Desktop packages
workflow, not the candidate artifact. Extract its ZIP and copy
`ZenPOS-Setup.exe` and `SHA256SUMS` to the USB. On the offline PC copy both
files to a local folder, then in PowerShell in that folder verify:

```powershell
$expected = ((Get-Content .\SHA256SUMS -Raw).Trim() -split '\s+')[0]
$actual = (Get-FileHash .\ZenPOS-Setup.exe -Algorithm SHA256).Hash
if ($actual -ne $expected) { throw 'Installer checksum mismatch: do not run' }
'Installer checksum verified'
```

Run `ZenPOS-Setup.exe` as the designated standard Windows till user (not
another administrator account). No internet, WSL, Docker, Git, Python,
Node, PostgreSQL installation or separate Visual C++ download is needed.
The installer uses `%LOCALAPPDATA%\Programs\ZenPOS Desktop`, bundles
app-local redistributable Visual C++ CRT DLLs and checks the native
Python, Django, PostgreSQL and Electron executables before completing.
A clean staged installation is verified by SHA-256 against the bundle's
manifest. An unsigned pilot installer may trigger SmartScreen: verify
provenance and checksum with the machine administrator. Do not disable
security software or circumvent organizational application-control policy.

On the last setup screen leave Launch ZenPOS now checked and click Finish.
Optionally select Start ZenPOS when I sign in to Windows. To turn this off,
press Win+R, enter shell:startup and remove the ZenPOS Desktop shortcut.
For later launches use the ZenPOS Desktop icon or search Start for ZenPOS.
First launch initializes the private database and may take several minutes.
At the login screen choose ZenPOS → Operator console → 1 to create the
initial platform administrator. The password is entered interactively and
stored hashed. No invitation or internet connection is required.

### Repair or install a newer build offline

1. If the app opens, create a backup from the operator console first. Close
   all shifts, close ZenPOS and its operator console, and wait for shutdown.
   If a previous crash left services running, reboot before retrying.
2. Keep `%LOCALAPPDATA%\ZenPOS-Desktop` intact. Do not remove `.env`,
   `postgres`, or `backups`, and do not uninstall to repair.
3. Verify the new installer SHA-256 as above and run it as the same Windows
   user. It extracts into a separate sibling directory, verifies checksums,
   tests native DLL loading and refuses to overwrite an active installation.
   It switches program folders only after those checks succeed, retaining
   previous program files in a sibling temporary-name `.previous` directory.
   On a failed directory switch it attempts to restore the previous folder.
4. Start ZenPOS, test the existing login, inventory and sale workflow.
   A new build takes a database dump before applying migrations. Do not
   restore only old program files after a schema-changing upgrade; use the
   corresponding database backup and contact support if rollback is needed.

For the reported `source code string cannot contain null bytes` error,
repair with the new verified installer rather than editing Python files.
If setup reaches the final program-folder replacement and fails, do not
uninstall or delete any ZenPOS directories. Close the operator console and
all application windows, restart Windows, and rerun setup from Downloads
or another folder outside the installed program directory. The installer
retries transient Windows file-lock errors for up to 45 attempts per move
and records the exact operation, Win32 error and original/staging/previous
paths in `%TEMP%\ZenPOS-Setup-swap.log`. If rollback cannot complete,
setup preserves both program folders; send the log to support. Do not
manually rename or delete them until their contents have been checked.
If verification still fails, inspect installer details and
`%TEMP%\ZenPOS-Setup-check.log` (if generated), or Diagnostics > Open logs.
Operator option 7 verifies installed program files without touching data.
A recurring checksum mismatch suggests an installation, storage or security
software issue that needs investigation; do not bypass the check.
If the UI itself has graphics-driver problems, close the app and try the
software-rendering option from PowerShell (sandbox remains enabled):

```powershell
& "$env:LOCALAPPDATA\Programs\ZenPOS Desktop\ZenPOS.exe" --software-rendering
```

### Windows acceptance evidence and limits

The identical installer must pass on Windows Server 2025 and Server 2022
hosted runners. The tests explicitly reject unsupported non-ASCII program
paths before installation, then install to an ASCII path with spaces, remove
build tools from PATH, run the actual installer, verify hashes, start the
local server, authenticate, back up, rehearse restoration, inject a damaged
Python dependency, simulate a transient Windows directory lock during the
program replacement, and repair the program while preserving the disposable
DB, config and backups. These hosted systems are not Windows 10/11 client
hardware, and they are not network-isolated. Before the client pilot, run a
fresh physical Windows 10/11 x64 install with Wi-Fi/Ethernet disconnected,
check launch and sign-in, a barcode sale, cash/manual M-Pesa, physical
receipt print, shift close, backup, shutdown, restart and repair. Keep a
working copy of the installer on the USB. If any step fails, record the
Windows build, system type, setup log, and desktop log before deploying.

Upstream compatibility and deployment references:
- [Electron Windows 7/8/8.1 deprecation](https://www.electronjs.org/blog/windows-7-to-8-1-deprecation-notice)
- [Python 3.13 for Windows](https://docs.python.org/3.13/using/windows.html)
- [EDB PostgreSQL Windows prerequisites](https://www.enterprisedb.com/docs/dev-guides/deploy/windows)
- [Microsoft app-local C++ runtime deployment](https://learn.microsoft.com/en-us/cpp/windows/choosing-a-deployment-method)
- [Windows 10 servicing information](https://learn.microsoft.com/en-us/windows/release-health/release-information/)
- [NSIS compression](https://nsis.sourceforge.io/Reference/SetCompressor)
- [uv dependency copy mode](https://docs.astral.sh/uv/reference/settings/#link-mode)

## Linux (Fedora and compatible modern desktop distributions)

Download and extract ZenPOS-Linux-x64.tar.gz into a new folder. As your
normal user, run:

```bash
cd path/to/extracted/zenpos-desktop
bash install.sh
```

The application is copied to ~/.local/opt/zenpos-desktop and gets an
application menu entry. You can also run ./zenpos-desktop directly from
the extracted folder. In another terminal, while ZenPOS is open:

```bash
~/.local/opt/zenpos-desktop/operator.sh bootstrap
```

Electron needs a working graphical session, supported glibc and desktop
libraries (GTK/NSS/graphics/audio) and Chromium sandbox support. Fedora
Workstation normally supplies these. Do not run with --no-sandbox. The
CI build targets Ubuntu 22.04 and is not a guarantee for every Linux
distribution or older laptop.

## Initial business setup

Sign in using the new platform operator, create the business and permanent
owner password, first branch and department. Managers can register physical tills
from My Shift using Register a till. Create a cashier and choose their department
for hybrid businesses. Leave Assigned till as Any available till to allow the
cashier to select an active till in their branch at shift opening. A cashier with a
department assignment must close their current shift before moving to another till.
Existing fixed till assignments can be cleared by a manager after closing shifts.
Create the catalogue, add stock and open a shift. No email invitation is needed.
For manual M-Pesa open the same local address with /admin/ appended
in a browser and authenticate as the platform admin. Enable manual
confirmation for the correct production Merchant Till Account. The cashier
must confirm the incoming merchant receipt and amount before recording
the transaction. Automated STK is disabled for this offline build.
Use the system print dialog and installed printer driver for receipts.
The built-in USB print helper is Windows-only.

## Local server and environment

Default web address http://127.0.0.1:18090 and database port 15432 are
independent of the previous Docker demonstration. Both listeners bind
to loopback. The desktop application starts the PostgreSQL and Django
processes on launch, checks readiness and stops them on normal exit.
Closing the app stops this standalone server. Leave it open during trading.
Automatic Windows service installation or LAN hosting is not part of this
edition. Windows setup offers an optional sign-in shortcut.

Data is stored separately from application files:

- Windows: %LOCALAPPDATA%\ZenPOS-Desktop
- Linux: ~/.local/share/zenpos-desktop (or XDG_DATA_HOME/zenpos-desktop)

The .env file is generated once with different random keys/passwords.
The PostgreSQL owner is used for initialization and migrations. Django
uses a separate restricted role. The OS till user can access its files
and local operator scripts; business roles do not create an OS security
boundary. Restrict the machine account and physical access accordingly.
Keep the entire data directory private and do not copy it to other PCs.

Close the desktop application before editing .env. Keep its four
generated secrets unchanged. Supported optional settings include
ZENPOS_HTTP_PORT, ZENPOS_DB_PORT, MPESA_* and EMAIL_* settings.
The host and database identity are deliberately fixed to local mode.
Adding external integrations requires additional configuration, actual
internet access and testing; the standalone renderer blocks external
requests and the retail UI does not send STK in this edition. Never
expose this HTTP loopback service to other network devices.

## Backups and maintenance

A daily dump is created while the app is running (first successful
startup/first check on each day). Run an additional backup at shift close
from ZenPOS Operator on Windows or operator.sh backup on Linux. The
verify-restore option restores a dump into a randomly named temporary
database, checks tables and removes that temporary database. It never
replaces the live database. The app needs to be running for these commands.

Copy the dumps regularly to a separate encrypted device. Keep a protected
copy of .env and retain the build version. Monitor logs and disk space.
A real recovery to a fresh machine must be rehearsed before live use.
There is no destructive one-click live database replacement.
On an update, keep the original data directory, back up and test on a
separate PC before replacing program files. The app automatically saves
a dump before migrations when its build version changes. The Windows installer supports staged repair and program replacement; automatic online updates and database rollback are out of scope.

## Pilot acceptance

Disconnect internet and verify installation, app launch, superadmin,
owner, cashier, opening stock, sale with barcode, cash/manual M-Pesa
payment, duplicate-code protection, physical printer, shift closing,
backup, restore rehearsal, clean shutdown and restart. Never use real
merchant receipt references for test sales. A fresh installation does
not import the Docker demo database. For a production release build with
the actual privacy contact instead of the pilot placeholder.

## Build

From a clean checkout, run the Desktop packages GitHub Actions workflow.
The Linux and Windows jobs build the same existing API/frontend. The
vendor binary archives are obtained from official sources and their
checksums are checked. Smoke tests start the packaged services on each
OS, exercise local routes, login, backup and test restore, stop and
restart. Artifacts contain program files only, not smoke-test data.
They are unsigned pilot builds. Windows release artifacts are published only after the same installer passes both Windows hosted-runner acceptance jobs. Physical scanner and printer validation and complete disconnected client-PC acceptance remain manual.

### Offline application updates

For an existing installation, use the ZenPOS-Desktop-Update artifact from
the most recent successful Desktop packages run on master. Confirm the
source commit and successful CI first. Extract the entire artifact into a
fresh local folder. A trusted USB drive can carry it to an offline till.
The kit runs code. Only use your own verified GitHub build. Its embedded
checksum detects damage but does not authenticate the publisher.

1. Finish pending sync, close shifts, make a database backup and verify
   it with ZenPOS Operator. Exit ZenPOS and Operator completely.
2. As the same Windows user, double-click Update-ZenPOS.cmd. On Fedora,
   open a terminal in the extracted folder and run `bash update.sh`.
   For a custom installation run the launcher from a terminal with
   `--install-dir "path to installation"`. If Python is outside the default
   location, use the installed Python directly with
   `-I -B apply_update.py --install-dir "path to installation"`.
3. Check the two revision IDs. Type UPDATE only for a known newer build.
   To test compatibility without installing, pass `--check`. Commit IDs
   are not ordered, so the updater cannot detect every downgrade.
4. Start ZenPOS normally. Verify login, branch, stock and a test transaction
   before reopening. Allow time for the normal pre-migration backup.

The update replaces the API and frontend, keeping the runtime, local data,
configuration and backups. It retains the prior server folder inside
resources for recovery. A failed file swap attempts to restore that folder.
If interrupted, preserve both folders and contact the operator. Database
migrations are separate. Never roll back program files over a migrated
database without checking schema compatibility and restoring the matching
backup if needed. A launcher or dependency change needs a full package.

### Busy-hour checkout acceptance test

For an existing Windows installation, finish the current basket and verify
a backup before applying the application update. Use the full Windows x64
installer if the updater reports an incompatible runtime. Keep the same
Windows user and installation path.

On a test till, scan the same barcode twice, then scan two distinct products.
Confirm the first quantity is two. Try an unknown code and verify that
checkout stays blocked until you acknowledge it. Use F2 to hold and F5 to
recall. Use Ctrl+/ to return to barcode entry. Complete a test cash sale
and start scanning immediately. The new basket must survive the previous
change notice disappearing. Verify one receipt and one transaction.
The cashier should see no phone pairing control.

For the separate Docker demo, the cashier changes in PR #129 only require
a web rebuild. Keep the local demo and Tailscale Compose overrides together.
Do not replace the demo database or import the Desktop database.
