"""Apply the cashier pilot application update without replacing data or runtime."""
import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

BASES = {
    "a443ccbd15479c2cf7071bfd6c8bda70b6b29713",
    "93596733dff40ab7562bdbcaaf9e9a6ee736ffca",  # original PR merge checkout
}


def main():
    default = (
        Path(os.environ["LOCALAPPDATA"]) / "Programs" / "ZenPOS Desktop"
        if os.name == "nt" else Path.home() / ".local/opt/zenpos-desktop"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-dir", type=Path, default=default)
    args = parser.parse_args()
    resources = args.install_dir.resolve() / "resources"
    server = resources / "server"
    version = (server / "version.txt").read_text().strip()
    if version not in BASES:
        raise SystemExit("This update is only compatible with the original desktop pilot build.")
    package = Path(__file__).with_name("server-update.zip")
    expected = Path(__file__).with_name("SHA256SUMS").read_text().split()[0]
    if hashlib.sha256(package.read_bytes()).hexdigest() != expected.lower():
        raise SystemExit("Checksum mismatch. Obtain a fresh download.")
    runtime = resources / "runtime" / ("python.exe" if os.name == "nt" else "bin/python3")
    state = subprocess.run(
        [str(runtime), "-I", str(server / "runtime.py"), "status"],
        cwd=server, text=True, capture_output=True, check=True,
    )
    if "PostgreSQL running: False" not in state.stdout:
        raise SystemExit("Back up and close ZenPOS Desktop before applying the update.")
    old = resources / ("server-before-" + version[:12])
    if old.exists():
        raise SystemExit(f"Previous program backup exists: {old}. Contact the operator before retrying.")
    with tempfile.TemporaryDirectory(prefix="zenpos-update-", dir=resources) as temp:
        staged = Path(temp) / "server"
        shutil.copytree(server, staged)
        for dirname in ("api", "frontend"):
            shutil.rmtree(staged / dirname)
        (staged / "version.txt").unlink()
        with ZipFile(package) as archive:
            for entry in archive.infolist():
                parts = Path(entry.filename).parts
                if (
                    not parts or parts[0] not in ("api", "frontend", "version.txt")
                    or ".." in parts or Path(entry.filename).is_absolute()
                    or "\\" in entry.filename
                ):
                    raise SystemExit("Unexpected update archive path.")
            archive.extractall(staged)
        if not all((staged / name).is_file() for name in (
            "api/manage.py", "api/requirements/base.txt", "frontend/index.html", "version.txt",
        )):
            raise SystemExit("Update archive is incomplete.")
        if (staged / "api/requirements/base.txt").read_bytes() != (server / "api/requirements/base.txt").read_bytes():
            raise SystemExit("Runtime requirements changed. Install a full package instead.")
        server.rename(old)
        try:
            staged.rename(server)
        except OSError:
            old.rename(server)
            raise
    print("Update installed. Existing data and credentials preserved.")
    print(f"Previous program files: {old}")
    print("Open ZenPOS Desktop and sign in again.")


if __name__ == "__main__":
    main()
