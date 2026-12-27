"""Submit one validated thermal receipt via the installed Windows spooler."""
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
vendor = HERE / "vendor"
dlls = os.add_dll_directory(str(vendor / "pywin32_system32"))
sys.path[:0] = [str(HERE), str(vendor / "pywin32_system32"), str(vendor / "win32"), str(vendor / "win32/lib")]

import win32print
from zenpos_usb import receipt_bytes, submit


def queues():
    rows = win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL, None, 2)
    return [row["pPrinterName"] for row in rows
            if (row.get("pPortName") or "").upper().startswith(("USB", "DOT4", "COM", "LPT"))]


def main():
    if sys.argv[1:] == ["--self-test"]:
        assert b"Test" in receipt_bytes("Test", 1, False)
        assert callable(win32print.WritePrinter)
        return
    job = json.loads(sys.stdin.buffer.read(512000))
    names = queues()
    if job["action"] == "list":
        print(json.dumps(names))
        return
    if job.get("printer") not in names:
        raise ValueError("Unavailable printer")
    if job["action"] == "print":
        submit(job["printer"], receipt_bytes(job["text"], job["copies"], False))
    elif job["action"] != "check":
        raise ValueError("Unknown action")
    print("true")


if __name__ == "__main__":
    main()
