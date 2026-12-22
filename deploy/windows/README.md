# Windows single-PC pilot

This deployment is for a short, supervised ZenPOS pilot on one Windows cashier PC.
It does not replace the HTTPS VPS production deployment.

## Requirements

- Windows 10/11 64-bit with virtualization enabled
- Docker Desktop using Linux containers
- PowerShell 5.1+ (PowerShell 7 recommended)
- At least 8 GB RAM recommended for Docker Desktop plus normal till use
- Barcode scanner operating as a keyboard/HID device
- For direct USB receipt printing: printer driver plus QZ Tray

## Install

1. Install and start Docker Desktop.
2. Clone/copy the reviewed ZenPOS release to the PC.
3. Open PowerShell in `deploy\windows`.
4. Run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\install.ps1
```

The installer creates `.env.windows` with independent random database, runtime,
Django and JWT secrets, builds the containers, preserves PostgreSQL in a named
Docker volume, and exposes ZenPOS only on `http://localhost:8090`.

Do not share or commit `.env.windows`. Never run `docker compose down -v`.

## Daily use

```powershell
.\start.ps1
```

To stop ZenPOS without deleting data:

```powershell
.\stop.ps1
```

For diagnostics:

```powershell
.\status.ps1
```

## Backups

Run `.\backup.ps1` after closeout and copy the resulting backup off the till PC.
A backup stored only on the same PC does not protect against disk loss or theft.

## Hardware

A USB barcode scanner that behaves as a keyboard needs no ZenPOS-specific driver.
For receipt printing, install the printer's Windows driver and QZ Tray, then test
the actual paper width, cutter, KES totals and line wrapping before live sales.

## Scope and limitations

- This is localhost-only and intended for one Windows till PC.
- It deliberately does not publish PostgreSQL or the API to the LAN.
- It is not suitable for restaurant PCs or multiple tills. Move to the reviewed
  VPS deployment when more than one workstation needs concurrent access.
- Live M-Pesa still requires provider onboarding and a reachable HTTPS callback.
  Manual M-Pesa reconciliation can be used only under the documented verification
  workflow.
- eTIMS/KRA acceptance is not provided by this deployment mode.
- Before a real pilot, complete scanner/printer UAT and a backup/restore rehearsal.
