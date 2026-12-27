# USB thermal printing

Use an installed USB queue that accepts raw ESC/POS bytes. Check the model's manual first. A printer that only accepts a proprietary graphics driver needs a different integration. The bridge prints ASCII text and replaces unsupported characters with ?. It does not open a cash drawer.

Run on the computer with the USB cable, outside Docker. Use a dedicated cashier OS account. The server can be remote. Replace the example queue and origin below with the exact installed name and the address before /pos. Only use a trusted ZenPOS site.

## Fedora

Install Python 3 and CUPS client tools. From the repository root run

```sh
lpstat -v
python3 deploy/usb/zenpos_usb.py --printer "Thermal" --origin https://pos.example.com
```

In another terminal read the local pairing key with `cat ~/.zenpos-usb-key`.

## Windows PowerShell

Install Python 3 and the printer driver. From the repository root run

```powershell
Get-Printer | Select-Object Name,PortName
py -m pip install pywin32
py deploy/usb/zenpos_usb.py --printer "Thermal" --origin https://pos.example.com
```

In another PowerShell window read the key with `Get-Content "$HOME\.zenpos-usb-key"`.

## Pair and test

1. Leave the process running. For daily use add the same command with absolute paths to the cashier account's startup applications. Add --cut only for a printer with a compatible automatic cutter.
2. In Settings → Receipt printer settings select the branch, till and USB thermal printer. Enter the same printer name and key. Select 58 or 80 mm paper, enable automatic printing and allow local access if the browser asks.
3. Use Test print and verify paper before saving. Confirm a test sale returns to checkout and a test till close prints one report. Keep the key private. This browser stores it in site storage. To revoke it, stop the bridge, delete the key file, restart and pair again.
4. A successful submission means the OS accepted the job. If no paper emerges check the queue, cable and paper before reprinting. Never repeat a sale or till close to recover a slip.

The bridge listens only on 127.0.0.1 port 17843. Do not forward this port. For local development an exact origin such as http://localhost:8090 also works. Existing QZ configurations remain available.
