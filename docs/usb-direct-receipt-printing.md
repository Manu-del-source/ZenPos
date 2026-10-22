# ZenPOS USB thermal receipt printing

ZenPOS uses QZ Tray as a local bridge between the web POS and a printer installed on the till. The browser print dialog is not used.

## Local till setup

1. Connect the USB thermal printer to the same computer running ZenPOS.
2. Install the printer's operating-system driver and confirm that it appears in the OS printer list. Printer model and ESC/POS compatibility are not yet known, so confirm this with a real device before production rollout.
3. Install and open [QZ Tray](https://qz.io/download/) on that computer. It must be running on every workstation that prints.
4. Open ZenPOS over HTTPS, complete a test sale in staging, select **Find printers**, and choose the installed thermal printer.
5. Print a low-value test receipt. Verify text alignment, KES amounts, line wrapping, paper width (58 mm vs 80 mm), and cutter behavior before using it for real sales.

## Security and prompts

QZ Tray uses a local secure WebSocket. Unsigned print requests may trigger QZ Tray's own trust/security prompt. This is separate from the browser print dialog. Fully silent printing requires correctly configured digital signing and trusted certificate setup; do not embed a private signing key in frontend code. This change does not configure signing.

## Troubleshooting

- If no printers appear, confirm QZ Tray is running and the USB printer is installed in the OS.
- If the print fails, check QZ Tray's logs, the selected printer name, and driver status.
- Receipt HTML currently uses an 80 mm print configuration. A 58 mm printer may require adjusting the print width and testing the backend receipt markup.
- Production remains unchanged while this branch and pull request are tested.
