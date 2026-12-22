# ZenPOS single till • offline Windows pilot

## Prepare on Fedora while online

Use a clean checkout of the reviewed release. If you have the ZenPOS-USB
artifact from the Windows USB kit workflow, extract it, open the directory
containing images.tar and run `bash prerequisites.sh`. Otherwise run

```bash
bash deploy/windows/offline/package.sh "$HOME/ZenPOS-USB"
cd "$HOME/ZenPOS-USB"
bash prerequisites.sh
sha256sum -c SHA256SUMS
(cd Dependencies && sha256sum -c SHA256SUMS)
```

The local build needs Docker Engine on x86-64, Python 3, Git and curl. Set
VITE_PRIVACY_OPERATOR_NAME and VITE_PRIVACY_CONTACT_EMAIL before building for
the client. The default contact is a placeholder. Include the printer vendor's
offline Windows driver. Copy the complete folder to an exFAT or NTFS drive.
Recheck hashes on the drive. Checksums detect damage, so use trusted media.
Keep backups separate. No live database or passwords belong in the kit.

## Prepare the spare PC

Use an up-to-date supported x64 Windows 11 PC with virtualization enabled,
8 GB RAM or more, administrator access and ample disk space (aim for 30 GB free).
Check the clock and Nairobi time zone. Verify the Microsoft and Docker digital
signatures under Properties before running installers. Use the official
[WSL offline instructions](https://learn.microsoft.com/windows/wsl/install#offline-install)
and [Docker requirements](https://docs.docker.com/desktop/setup/install/windows-install/).

1. Install Dependencies/WSL-x64.msi. In elevated PowerShell run
   `dism.exe /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart`.
   Restart and check `wsl --version` (at least 2.1.5). If Windows needs missing
   components or servicing updates, stop and obtain matching installation media.
2. Install Dependencies/DockerDesktopInstaller.exe using WSL 2. Confirm the
   client qualifies for the Docker Desktop licence and can start without an
   enforced online login. Restart if prompted. Under the designated Windows
   till account enable Docker startup at sign-in. Use Linux containers.
3. With internet disconnected run `docker info`. Once the engine is ready,
   double-click Install-ZenPOS.bat from the extracted folder. No Git or internet
   is needed at this stage. Keep using this Windows account. The scripts and
   new keys stay under %LOCALAPPDATA%\\ZenPOS. Keep this directory private.
4. In PowerShell create a platform operator on the fresh database.

```powershell
Set-Location "$env:LOCALAPPDATA\ZenPOS"
docker compose --env-file .env.windows -f docker-compose.windows.yml exec api python manage.py bootstrap_superuser
```

Open http://localhost:8090 and create the store, permanent owner password,
branch, retail department, till and cashier. Add products and opening stock.
For manual M-Pesa sign in at http://localhost:8090/admin/ as the platform operator. Under Payments open Merchant till accounts and configure an active production merchant till with manual
confirmation enabled for that branch. Verify the receipt and amount on the
merchant device before recording a code. No automated STK or external services
are available offline. If the local API stops, reconcile pending payments
before trying again. Do not collect the money twice.

## Acceptance and daily operation

Remove the USB. With networking off, restart Windows, sign in, wait for Docker,
then run Start-ZenPOS.bat from %LOCALAPPDATA%\ZenPOS. Open a shift, scan,
take cash, check stock, print and reprint a receipt. Confirm that manual
M-Pesa requires merchant verification and rejects reused references. Close
the shift and compare totals. Restart and check that sales persist. Test
with designated pilot data before live trading. Keep the existing POS available.

Run Backup-ZenPOS.bat each day with the database running. Copy the validated
dump from backups to a separate encrypted drive. Rehearse a restore to an
isolated database before accepting the pilot. Use Verify-Restore-ZenPOS.bat to check the latest local backup in a disposable
container. This checks the dump without replacing the live database. Run
Schedule-ZenPOS.bat once to enable a daily 18:00 local backup while the till
user is signed in and Docker is running. Check the scheduled task and new
dump every day. Monitor free space because old dumps are retained. Use
Status-ZenPOS.bat for diagnostics and Stop-ZenPOS.bat for a planned stop.
Never remove the Docker volume, reset Docker, or overwrite .env.windows.
This is a fresh install kit, not an upgrade. If startup fails after copying,
fix the reported error and rerun `powershell -ExecutionPolicy Bypass -File .\install.ps1`
from the installed directory. Never expose this local HTTP service to the LAN.
