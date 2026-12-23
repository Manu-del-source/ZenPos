"""Seal a Windows payload and verify installed bytes without external packages.

The installer checks a fresh staging directory before touching the old program
files. This detects corruption; authenticity still depends on the outer installer
checksum/provenance (or code signing). No business data is read or modified.
"""
import argparse
import csv
import ctypes
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

MANIFEST = "bundle-sha256.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def seal(root):
    records = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise RuntimeError(f"Unexpected link in bundle: {path}")
        if not path.is_file() or path == root / MANIFEST:
            continue
        relative = path.relative_to(root).as_posix()
        if relative.startswith("resources/server/") and path.suffix == ".py" and b"\0" in path.read_bytes():
            raise RuntimeError(f"NUL bytes in Python source: {relative}")
        records[relative] = digest(path)
    if not records:
        raise RuntimeError("Empty bundle")
    (root / MANIFEST).write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    print(f"Sealed {len(records)} files", flush=True)


def verify(root):
    records = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    required = {"ZenPOS.exe", "resources/runtime/python.exe", "resources/server/runtime.py",
                "resources/server/vendor/dotenv/__init__.py", "resources/pgsql/bin/postgres.exe"}
    if not isinstance(records, dict) or not required <= records.keys():
        raise RuntimeError("Invalid or incomplete bundle manifest")
    for index, (relative, expected) in enumerate(records.items(), 1):
        path = root / relative
        if not path.resolve().is_relative_to(root) or not path.is_file() or path.is_symlink():
            raise RuntimeError(f"Missing or invalid file: {relative}")
        if digest(path) != expected:
            raise RuntimeError(f"Checksum mismatch: {relative}")
        if index % 500 == 0:
            print(f"Verified {index}/{len(records)} files", flush=True)
    print(f"Verified all {len(records)} bundled files", flush=True)


def check_target(target, root):
    """Refuse arbitrary directories, data paths and repair while ZenPOS is active."""
    target = target.resolve()
    data = (Path(os.environ["LOCALAPPDATA"]) / "ZenPOS-Desktop").resolve()
    if target.is_relative_to(data) or data.is_relative_to(target):
        raise RuntimeError("Installation path overlaps the protected business data folder")
    if target.exists() and (not target.is_dir() or (any(target.iterdir()) and not (
            (target / "ZenPOS.exe").is_file() and (target / "resources/server/version.txt").is_file()))):
        raise RuntimeError("Installation path is not an empty folder or recognized ZenPOS installation")
    system32 = Path(os.environ["SystemRoot"]) / "System32"
    output = subprocess.check_output([str(system32 / "tasklist.exe"), "/FI", "IMAGENAME eq ZenPOS.exe",
                                      "/FO", "CSV", "/NH"], text=True, errors="replace", timeout=30)
    if any(row and row[0].casefold() == "zenpos.exe" for row in csv.reader(output.splitlines())):
        raise RuntimeError("Close ZenPOS Desktop completely before installing or repairing")
    lock = data / "server.lock"
    if lock.exists():
        import msvcrt
        with lock.open("r+b") as stream:
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("ZenPOS local server is still running. Close it before repairing.") from exc
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    # A crash might leave PostgreSQL running after the supervisor exited.
    # Never force-kill it, and never repair over an active cluster.
    cluster = data / "postgres"
    if (cluster / "postmaster.pid").exists():
        result = subprocess.run([str(root / "resources/pgsql/bin/pg_ctl.exe"),
                                 "-D", str(cluster), "status"], capture_output=True, timeout=30)
        # PostgreSQL documents 3 as not running; other results are unsafe.
        if result.returncode != 3:
            raise RuntimeError("PostgreSQL may still be running. Close ZenPOS or reboot before repairing; do not delete database files.")


def preflight(root):
    if sys.getwindowsversion().platform_version < (10, 0, 17763):
        raise RuntimeError("ZenPOS requires Windows 10 version 1809 or newer (64-bit)")
    # Suppress blocking missing-DLL dialogs from the native child processes.
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    sys.path.insert(0, str(root / "resources/server/vendor"))
    django = importlib.import_module("django")
    psycopg = importlib.import_module("psycopg")
    for module in ("dotenv", "ssl", "waitress", "whitenoise", "rest_framework", "google.auth"):
        importlib.import_module(module)
    print(f"Python {sys.version.split()[0]}, Django {django.get_version()}, PostgreSQL client {psycopg.__version__}", flush=True)
    for command in ("postgres", "initdb", "pg_ctl", "pg_dump", "pg_restore", "psql"):
        subprocess.run([str(root / "resources/pgsql/bin" / (command + ".exe")), "--version"],
                       check=True, timeout=30, stdin=subprocess.DEVNULL)
    # Load the actual Electron native executable without opening a GUI or DB.
    subprocess.run([str(root / "ZenPOS.exe"), "--version"], check=True, timeout=30,
                   env={**os.environ, "ELECTRON_RUN_AS_NODE": "1"}, stdin=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("seal", "verify", "install-check", "target-check"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--target", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if args.action == "seal":
        seal(root)
    elif args.action == "verify":
        verify(root)
    else:
        if args.target is None:
            parser.error("--target is required")
        if args.action == "install-check":
            verify(root)
            preflight(root)
        check_target(args.target, root)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        message = f"ZenPOS installation check failed: {exc}"
        print(message, file=sys.stderr, flush=True)
        if len(sys.argv) > 1 and sys.argv[1] in {"install-check", "target-check"}:
            try:
                log = Path(tempfile.gettempdir()) / "ZenPOS-Setup-check.log"
                log.write_text(message + "\n", encoding="utf-8")
                print(f"Diagnostic log: {log}", flush=True)
            except OSError:
                pass
        sys.exit(1)
