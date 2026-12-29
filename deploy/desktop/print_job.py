"""Submit one validated thermal receipt via the installed Windows spooler."""
import json
import os
import re
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
vendor = HERE / "vendor"
dlls = os.add_dll_directory(str(vendor / "pywin32_system32"))
sys.path[:0] = [str(HERE), str(vendor / "pywin32_system32"), str(vendor / "win32"), str(vendor / "win32/lib")]

import win32print
from zenpos_usb import receipt_bytes, submit


# Windows PRINTER_INFO_2 status flags. Busy, warming and printing are
# queueable. Windows may still report zero when a device is unplugged.
BLOCKED = (0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x40 | 0x80 | 0x100 | 0x800 |
           0x1000 | 0x100000 | 0x400000 | 0x800000)
WORK_OFFLINE = 0x400


def ready(row):
    return not ((row.get("Status", 0) & BLOCKED) or
                (row.get("Attributes", 0) & WORK_OFFLINE))


def candidate(row):
    port = (row.get("pPortName") or "").upper()
    if not re.fullmatch(r"(?:USB|DOT4)\d+:?", port):
        return None
    name = row["pPrinterName"]
    label = (name + " " + (row.get("pDriverName") or "")).upper()
    if re.search(r"PDF|XPS|ONENOTE|FAX|LABEL|BARCODE|ZEBRA|VIRTUAL|DOCUMENT WRITER", label):
        return None
    if not re.search(r"\bRECEIPT\b|\bESC[\s/-]*POS\b|\bPOS[\s_-]*(?:58|80)|"
                     r"\bTM[- ]?T(?:20|70|82|88|100)|\bTHERMAL\b.*(?:58|80)\s*MM|"
                     r"(?:58|80)\s*MM.*\bTHERMAL\b|\bXP[- ]?(?:58|80)", label):
        return None
    paper = "58mm" if re.search(r"(?:POS|XP)[\s_-]*58|\b58\s*MM", label) else "80mm"
    return {"printer": name, "paper": paper, "ready": ready(row)}


def queues():
    rows = win32print.EnumPrinters(win32print.PRINTER_ENUM_LOCAL, None, 2)
    return [row for row in rows if row.get("pPrinterName") and
            (row.get("pPortName") or "").upper().startswith(("USB", "DOT4", "COM", "LPT"))]


def main():
    if sys.argv[1:] == ["--self-test"]:
        assert b"Test" in receipt_bytes("Test", 1, False)
        assert callable(win32print.WritePrinter)
        sample = {"pPortName": "USB001", "pPrinterName": "Officepoint 80mm Thermal Receipt Printer"}
        assert candidate(sample) == {"printer": sample["pPrinterName"], "paper": "80mm", "ready": True}
        assert candidate(dict(sample, pPrinterName="POS-58"))["paper"] == "58mm"
        assert not candidate(dict(sample, Status=0x80))["ready"]
        assert not candidate(dict(sample, Attributes=WORK_OFFLINE))["ready"]
        assert candidate(dict(sample, pPrinterName="Thermal Label Printer 80mm")) is None
        assert candidate(dict(sample, pPrinterName="Office printer")) is None
        assert candidate(dict(sample, pPortName="FILE:")) is None
        return
    job = json.loads(sys.stdin.buffer.read(512000))
    rows = queues()
    if job["action"] == "detect":
        print(json.dumps([item for row in rows if (item := candidate(row))]))
        return
    names = [row["pPrinterName"] for row in rows if ready(row)]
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
