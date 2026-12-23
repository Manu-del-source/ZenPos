# ZenPOS Desktop — standalone pilot

Native single-computer edition for Windows x64 and desktop Linux x86-64.
The package contains Electron, a portable Python runtime, Django/Waitress,
the built React application and PostgreSQL 16. There is no Docker, WSL,
Git, Python or Node installation required on the till. Builds download
dependencies on GitHub Actions; the installed application starts locally.

## Windows

Download the Windows artifact, extract it, and run ZenPOS-Setup.exe as the
designated Windows till user. This unsigned pilot installer may show a
SmartScreen warning. Verify its published SHA256 and provenance and review
with the machine administrator. Do not disable security software.
Open ZenPOS Desktop from Start or the desktop. The installer uses
%LOCALAPPDATA%\Programs\ZenPOS Desktop. Open the ZenPOS Operator Start menu
shortcut while the app is running, then choose Create initial platform
administrator. The password is entered interactively and stored hashed.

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
Direct QZ/USB printing through the desktop shell is not included.

## Local server and environment

Default web address http://127.0.0.1:18090 and database port 15432 are
independent of the previous Docker demonstration. Both listeners bind
to loopback. The desktop application starts the PostgreSQL and Django
processes on launch, checks readiness and stops them on normal exit.
Closing the app stops this standalone server. Leave it open during trading.
Automatic Windows service installation or LAN hosting is not part of this
edition. To start at sign-in, add a shortcut to the OS login-startup list.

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
a dump before migrations when its build version changes. The installer
is fresh-install-only; automated updates and rollback are out of scope.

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
They are unsigned pilot builds. Physical scanner and printer validation,
installer clicks, and complete offline sale acceptance remain manual.

### Original pilot cashier update

The `ZenPOS-Desktop-Cashier-Update` artifact for the floating-cashier change
is an application-only update, not a standalone installer. It is compatible
only with the original pilot build (source a443ccbd15479c2cf7071bfd6c8bda70b6b29713,
packaged PR merge checkout 93596733dff40ab7562bdbcaaf9e9a6ee736ffca).
The build verifies that the runtime and dependencies have not changed.
Back up the database from ZenPOS Operator while the app is still running,
close all active shifts, quit the application completely, and extract the
update artifact into a new directory. Run from that directory:

Linux:

```bash
~/.local/opt/zenpos-desktop/resources/runtime/bin/python3 -I apply_cashier_update.py
```

Windows PowerShell:

```powershell
& "$env:LOCALAPPDATA\Programs\ZenPOS Desktop\resources\runtime\python.exe" -I .\apply_cashier_update.py
```

The updater checks the installed version and archive checksum, checks that
PostgreSQL is stopped, and retains the previous program directory. It does
not replace the database, generated .env, logs or backup directory.
Restart ZenPOS, sign in again, and test the shift and sale flow. For newer
or incompatible builds use a full installer and preserve the data directory.
