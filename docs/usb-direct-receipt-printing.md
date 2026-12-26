# ZenPOS thermal receipt printing

ZenPOS uses QZ Tray on the workstation to send HTML receipts to an installed OS printer queue. This is not a raw USB/serial/ESC-POS driver or a native printing bridge. Configure the OS driver and test the actual hardware before rollout.

## Configure each till

1. Connect the printer, install its OS driver and verify that the OS can print.
2. Install and run [QZ Tray](https://qz.io/download/) on the workstation.
3. An authorized branch manager opens Settings → Receipt printer settings, selects branch and till, selects Find printers and chooses the real installed printer.
4. Choose 58 or 80 mm paper, copies and automatic printing. Save, then run Test print.
5. Complete a test sale and verify the printed receipt, amounts, wrapping, paper feed and checkout reset. Paper cutting and cash drawer behavior depend on the OS printer driver; ZenPOS does not send raw cutter/drawer commands here.

Settings are stored in the workstation's browser profile, partitioned by organization, branch and till. Repeat setup on each workstation or browser profile. QZ Tray may display its own trust prompt; fully silent printing needs correctly configured signing and trust, which this change does not implement. Do not embed private keys in frontend code.

## Checkout

After a confirmed sale, a print attempt uses the saved server receipt. The supermarket register displays a short completion confirmation and returns to scanning after three seconds or Enter. The active till, shift and phone scanner are retained. Offline cash sales are marked saved locally; printing is attempted only after the server confirms synchronization. Restaurant bill checkout returns to bill lookup when the observed bill changes from unpaid to paid; previously paid bills are not automatically reprinted.

## Failure and recovery

Print attempts are recorded in browser local storage by till and sale. Pending, sending and unknown outcomes are not retried automatically, to avoid printing twice after a crash or lost response. A failure before submission can be retried explicitly in printer settings. A submitted job means accepted by QZ, not proof that paper actually exited the printer. A failed printer does not undo a sale. Use sales history for deliberate reprints after checking the physical printer.

Browser-local records are not a server-side audit or shared print queue. Clearing browser storage removes them; use one configured workstation per till and do not retry uncertain outcomes from a second workstation. A crash between sale confirmation and recording a print attempt requires a deliberate reprint from sales history. Test actual printer and QZ trust setup on Windows/Fedora before production use.
