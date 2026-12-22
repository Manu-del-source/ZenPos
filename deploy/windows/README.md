# ZenPOS Windows single-PC pilot installation runbook

For a PC without internet use the [offline USB guide](offline/OFFLINE.md). The normal installer below requires downloads.

This is the field runbook for installing ZenPOS for a supervised pilot on **one Windows supermarket till PC**. Follow it from top to bottom at the client site. The pilot keeps the application and PostgreSQL database on that PC and exposes ZenPOS only to that same computer at `http://localhost:8090`.

This deployment does **not** replace the reviewed HTTPS/VPS deployment. When the client later needs the restaurant, a second till, or another workstation, migrate the pilot data to the server deployment rather than exposing this localhost installation to the LAN.

## 1. Before going to the client

Take or obtain:
- the reviewed ZenPOS release/commit;
- client business name, phone/contact and branch name;
- intended owner/manager and cashier accounts;
- current product catalogue with SKU/barcode, selling price and cost price;
- opening stock quantities;
- receipt header/business details;
- the actual barcode scanner and thermal receipt printer details if available;
- an external encrypted USB drive or approved remote location for backups.

Do not take demo customer data or reuse development passwords.

## 2. Check the Windows till PC

The supported pilot target is Windows 10/11 64-bit with hardware virtualization enabled. At least 8 GB RAM is recommended because Docker Desktop, Windows, the browser and printer software run together.

Check:
1. Windows is activated, patched and has a password-protected administrator account.
2. Date, time and Africa/Nairobi timezone are correct.
3. At least 20 GB free disk space is available before installation.
4. Virtualization is enabled in Task Manager -> Performance -> CPU.
5. The barcode scanner and receipt printer have working USB ports.
6. Windows sleep/hibernate will not interrupt trading. Configure the till according to the client's power policy; do not disable security controls merely for convenience.

If Docker Desktop reports that WSL 2 or virtualization is unavailable, fix that Windows prerequisite before installing ZenPOS.

## 3. Install Docker Desktop

Install the current supported Docker Desktop for Windows from Docker's official installer. Use the WSL 2/Linux containers backend. Reboot if the installer requests it.

Start Docker Desktop and wait until its engine reports running. Open PowerShell and verify:

```powershell
docker version
docker compose version
docker info
```

Do not continue until all three commands work.

Configure Docker Desktop to start with Windows for the pilot operator account. ZenPOS containers themselves use restart policies, but Docker Desktop must be running before they can start.

## 4. Put the reviewed ZenPOS release on the PC

Use a reviewed release/commit, not an arbitrary development branch. Put it in a restricted local folder such as:

```text
C:\ZenPOS
```

Normal cashier staff do not need GitHub credentials or access to edit the deployment files.

The Windows pilot files are under:

```text
C:\ZenPOS\deploy\windows
```

## 5. First installation

Open PowerShell in `C:\ZenPOS\deploy\windows` and run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\install.ps1
```

The script:
- verifies Docker is installed and running;
- creates `.env.windows` if it does not exist;
- generates independent random PostgreSQL owner, PostgreSQL runtime, Django and JWT secrets;
- validates the Compose configuration;
- builds ZenPOS;
- creates the persistent PostgreSQL Docker volume;
- runs database migrations and provisions the restricted runtime database role;
- starts the API and web services;
- waits for health checks.

Do not share, upload or commit `.env.windows`. Do not replace its secrets after the client begins trading unless following a reviewed credential-rotation/recovery procedure.

**Never run `docker compose down -v` or delete/prune the ZenPOS database volume.** The `-v` option deletes the client's local database.

When installation completes, open:

```text
http://localhost:8090
```

Only the same PC can reach this address.

## 6. Verify the installation before onboarding

Run:

```powershell
.\status.ps1
```

Confirm the database, API and web containers are running/healthy. Open `http://localhost:8090` and confirm the sign-in page loads without a Django debug traceback.

If startup fails, use `.\status.ps1` and preserve the output for troubleshooting. Do not reset the database as a first response to an error.

## 7. Create the initial ZenPOS operator

For a fresh installation only, use the API container to run the existing interactive bootstrap command:

```powershell
docker compose --env-file .env.windows -f docker-compose.windows.yml exec api python manage.py bootstrap_superuser
```

Create one platform operator with a unique strong password. Store that credential in the operator's password manager. Do not give the platform super-admin password to the cashier.

Sign in as the platform operator and onboard the client's real business. Do not create demo organizations on the client's pilot database.

## 8. Configure this client's supermarket pilot

For this two-week pilot configure only what they are actually testing:

- one client organization;
- business type supporting retail/supermarket operation;
- one branch, normally the client's supermarket location;
- one physical till, e.g. `Supermarket Till 01`;
- Africa/Nairobi timezone;
- KES currency;
- owner/manager account;
- cashier account(s) with least privilege.

Do **not** create a second physical till merely for the future restaurant. The restaurant can be configured later after the supermarket pilot is accepted.

Verify that a cashier can open the assigned till and make sales but cannot access super-admin or unauthorized management functions.

## 9. Load the supermarket catalogue

Use **Inventory -> CSV catalogue** for a large catalogue. The documented CSV flow supports product name, SKU, barcode, selling price, cost price, unit, low-stock threshold and inventory tracking.

Always run the import validation/dry-run first. Fix every reported error before committing the import. Existing/duplicate barcodes are rejected.

New catalogue products start with zero stock. Record the client's real opening quantities using the authorized stock-count/receiving workflow; do not directly edit database balances.

Before live trading, spot-check products against the shelf:
- barcode scans the correct item;
- product name is recognizable;
- selling price is correct;
- cost price is correct where required;
- opening stock is reasonable;
- inactive products cannot be sold accidentally.

## 10. Barcode scanner setup

Most USB supermarket scanners operate as keyboard/HID devices.

1. Connect the scanner to the Windows till.
2. Open Notepad.
3. Scan several real product barcodes.
4. Confirm each barcode is typed exactly once and ends correctly.
5. Open ZenPOS cashier POS.
6. Scan the same products.
7. Confirm the correct product enters the cart without needing a visible product catalogue.

Test fast consecutive scans and an unknown barcode. An unknown barcode must not silently select another product.

## 11. Thermal receipt printer

ZenPOS direct USB printing uses QZ Tray as the bridge between the browser and the printer.

1. Install the manufacturer's Windows printer driver.
2. Confirm Windows can print a test page.
3. Install QZ Tray from its official distribution.
4. Start QZ Tray.
5. In ZenPOS complete a controlled low-value test sale.
6. Find/select the printer and print the receipt.
7. Verify business details, items, quantities, KES totals, tender/payment method, line wrapping, paper width and cutter behaviour.

The current receipt path must be physically tested against the client's printer. In particular confirm whether it is 58 mm or 80 mm. Unsigned QZ Tray requests may show a trust prompt; do not disable Windows security or place a private signing key in frontend code to bypass it.

## 12. Payments for the pilot

### Cash
Run a real workflow test: opening float -> sale -> receipt -> expected cash -> shift close.

### Manual M-Pesa
Use the documented ZenPOS manual M-Pesa verification/reconciliation workflow. Staff must verify against the merchant's authoritative notification/statement/business portal. A customer's SMS or screenshot alone is not sufficient evidence.

Do not store a customer's M-Pesa phone number merely for payment processing.

### Live M-Pesa
The localhost pilot cannot receive public Safaricom callbacks by itself. Do not configure live Daraja credentials until provider onboarding and a reviewed reachable HTTPS callback deployment are ready.

### Card
Record card as its own supported tender/reconciliation method where configured. Do not record card receipts as cash merely to balance the till; that corrupts cash reconciliation.

### eTIMS
This pilot deployment does not claim KRA/eTIMS acceptance. Do not represent a ZenPOS operational receipt as a KRA fiscal receipt unless the client's approved eTIMS integration has separately been completed and verified.

## 13. Mandatory pre-live test

Before the first customer transaction, complete at least:
1. cashier login;
2. open till/shift with known float;
3. scan a known product;
4. scan an unknown barcode;
5. change quantity where permitted;
6. cash sale;
7. manual M-Pesa test under the approved workflow;
8. card tender if the client uses it and it is configured;
9. receipt print;
10. stock reduction;
11. return/refund test with authorization;
12. close shift and count cash;
13. manager closeout review;
14. X report;
15. Z-close workflow in a controlled test day where appropriate;
16. backup;
17. reboot Windows and confirm Docker/ZenPOS recovery.

Record any discrepancy before opening the pilot to customers.

## 14. Daily cashier procedure

At the beginning of trading:
1. Start/sign in to Windows.
2. Confirm Docker Desktop is running.
3. If ZenPOS is not already available, open PowerShell in `deploy\windows` and run:

```powershell
.\start.ps1
```

4. Open `http://localhost:8090`.
5. Cashier signs in with their own account.
6. Open the assigned supermarket till/shift and record the actual opening float.

During trading, use the cashier account for sales. Managers use their own account for approvals/reviews. Do not share the platform operator account.

## 15. End-of-day procedure

1. Resolve legitimate pending transactions according to the payment runbook.
2. Count the physical cash drawer.
3. Close the cashier shift.
4. Review expected versus actual cash and variance.
5. Manager reviews the daily closeout/X/Z workflow as applicable.
6. Run:

```powershell
.\backup.ps1
```

7. Copy the resulting validated dump from `deploy\windows\backups` to the approved separate encrypted storage.

A backup that exists only on the till PC does not protect the client against theft, disk failure or loss of the whole computer.

## 16. Stopping ZenPOS safely

To stop the application containers without deleting data:

```powershell
.\stop.ps1
```

Normal Windows shutdown can then proceed.

Do not delete Docker volumes, run volume-prune commands, reset Docker Desktop to factory defaults, uninstall Docker while client data is only inside its volume, or manually delete `.env.windows`.

## 17. Reboot/recovery check

During installation, deliberately reboot the PC once before live use.

After Windows starts:
1. sign in;
2. confirm Docker Desktop starts;
3. wait for Docker;
4. run `.\start.ps1` if needed;
5. open ZenPOS;
6. confirm previous products/configuration remain;
7. confirm the cashier can sign in;
8. print another test receipt.

A reboot must never create a new empty organization/database.

## 18. Troubleshooting

### ZenPOS page does not open

Run:

```powershell
.\status.ps1
```

Confirm Docker Desktop is running. Do not reinstall or delete the database volume.

### Docker command not found

Docker Desktop is not installed correctly or PowerShell has not picked up its PATH. Restart PowerShell/Windows after completing Docker installation.

### Docker engine is not running

Start Docker Desktop and wait for it to report ready, then run `.\start.ps1`.

### Product does not appear after scanning

Test the scanner in Notepad first. Compare the exact scanned barcode with the barcode stored for the product. Do not create duplicate barcodes as a workaround.

### Printer is not found

Confirm the Windows driver can see the printer, QZ Tray is running, and the correct printer is selected. Check QZ Tray logs before changing ZenPOS.

### Data appears missing after restart

Stop. Do not initialize another business and do not delete/recreate volumes. Run `.\status.ps1`, inspect the active Compose project/volume, and recover from the verified backup only after identifying what happened.

## 19. Pilot support rules

During the two-week trial:
- keep the installed release/commit recorded;
- do not auto-deploy every GitHub commit to the client's till;
- deploy fixes only after review and backup;
- take a backup before every software update;
- record client-reported defects and the transaction/time involved;
- do not directly edit financial, payment, stock or audit database rows to make reports balance;
- preserve logs needed to investigate incidents, while protecting customer/business information.

## 20. End of the two-week pilot

Before changing or removing anything, take and verify a final backup.

If the client continues with one till, keep the reviewed Windows pilot only while its operational limitations remain acceptable.

If the client moves to supermarket + restaurant, another PC, or multiple simultaneous tills, move ZenPOS to the reviewed server/VPS architecture. Restore/migrate the pilot data using the repository's backup/recovery process, verify organization, products, stock, users, sales and reports, and only then point the workstations to the server.

Do not expose PostgreSQL, Django port 8000, or this Windows localhost pilot directly to the LAN to create an improvised multi-PC deployment.

## 21. Files in this Windows deployment

- `docker-compose.windows.yml` — localhost single-PC container stack.
- `.env.windows.example` — safe configuration template.
- `.env.windows` — generated secrets; private and never committed.
- `install.ps1` — first installation/build.
- `start.ps1` — normal startup and browser launch.
- `stop.ps1` — safe container stop without deleting data.
- `status.ps1` — service status and diagnostic logs.
- `backup.ps1` — validated binary PostgreSQL backup.
- `nginx.windows.conf` — local HTTP reverse proxy.

## 22. Related ZenPOS documentation

Read these when the task requires more detail:
- `docs/CATALOGUE-IMPORT.md` — bulk catalogue onboarding.
- `docs/DAILY-CLOSEOUT.md` — shift closeout and X/Z reporting.
- `docs/manual-mpesa-reconciliation.md` — manual M-Pesa controls.
- `docs/usb-direct-receipt-printing.md` — QZ Tray/thermal printer setup.
- `docs/CLIENT-HANDOVER-CHECKLIST.md` — client handover controls.
- `docs/SELF-HOSTED-DEPLOYMENT.md` — permanent server/VPS installation.
- `docs/PRODUCTION-READINESS.md` — remaining acceptance/deployment gates.

## Pilot acceptance gate

Do not call the installation production-ready merely because the containers start. For this client, acceptance requires the actual Windows PC, actual scanner, actual thermal printer, real catalogue sample, staff workflow, shift closeout and backup/recovery test to pass. Any failed item should be resolved or explicitly documented before relying on ZenPOS for live trading.
