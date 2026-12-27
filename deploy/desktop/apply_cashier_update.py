"""Update an installed ZenPOS Desktop application from a trusted offline kit."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import tempfile
from zipfile import ZipFile, BadZipFile

EXPECTED = "@PAYLOAD_SHA256@"
PARTS = ("api", "frontend", "version.txt")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def revision(path):
    value = (path / "version.txt").read_text().strip()
    require(re.fullmatch("[0-9a-f]{40}", value), "Invalid desktop version.")
    return value


def prepare(package, resources, stage):
    with package.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == EXPECTED,
                "Checksum mismatch. Download a fresh update.")
        with ZipFile(stream) as archive:
            for entry in archive.infolist():
                path = PureWindowsPath(entry.filename)
                require(path.parts and not path.anchor and ".." not in path.parts
                        and not any(c in entry.filename for c in ":\\")
                        and path.parts[0] in (*PARTS, "compat"), "Invalid archive path.")
            archive.extractall(stage)
    for name in ("frontend/index.html", "api/manage.py", "api/requirements/base.txt"):
        require((stage / name).is_file(), "Incomplete update.")
    server = resources / "server"
    for name in ("main.cjs", "package.json", "runtime.py", "worker.py"):
        folder = resources / "app" if name in ("main.cjs", "package.json") else server
        require((folder / name).read_bytes() == (stage / "compat" / name).read_bytes(),
                f"{name} changed. A full desktop package is required.")
    def dependencies(root):
        folder = root / "api/requirements"
        return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    require(dependencies(server) == dependencies(stage),
            "Python dependencies changed. A full desktop package is required.")
    shutil.rmtree(stage / "compat")
    return revision(stage)


def swap(root, stage, old):
    server = root / "resources/server"
    manifest = root / "bundle-sha256.json"
    replacement = stage.parent / "manifest.new"
    if manifest.exists() or os.name == "nt":
        records = json.loads(manifest.read_text(encoding="utf-8"))
        prefix = "resources/server/"
        records = {k: v for k, v in records.items() if not k.startswith(
            (prefix + "api/", prefix + "frontend/"))}
        for path in stage.rglob("*"):
            if path.is_file():
                records[prefix + path.relative_to(stage).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        replacement.write_text(json.dumps(records, indent=2), encoding="utf-8")
    for child in server.iterdir():
        if child.name not in PARTS:
            target = stage / child.name
            if child.is_dir():
                shutil.copytree(child, target)
            else:
                shutil.copy2(child, target)
    server.rename(old)
    try:
        stage.rename(server)
        if replacement.exists():
            replacement.replace(manifest)
    except OSError:
        if server.exists():
            server.rename(stage)
        old.rename(server)
        raise


def update(root, package, check=False):
    resources = root / "resources"
    server = resources / "server"
    current = revision(server)
    with tempfile.TemporaryDirectory(prefix="zenpos-update-", dir=resources) as temp:
        stage = Path(temp) / "server"
        target = prepare(package, resources, stage)
        print(f"Installed {current[:12]}  ->  Update {target[:12]}")
        if current == target:
            print("Already installed.")
            return
        old = resources / ("server-before-" + current[:12])
        require(not old.exists() and not (resources / ("server-before-" + target[:12])).exists(),
                "Previous version detected. Review the installation before changing versions.")
        if check:
            print("Application files are compatible. No changes made.")
            return
        spec = importlib.util.spec_from_file_location("desktop_runtime", server / "runtime.py")
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        data = runtime.default_data()
        require(data.is_dir(), "Start ZenPOS once under the till account before updating.")
        if input("Close shifts, back up and exit ZenPOS. Type UPDATE to continue: ").strip() != "UPDATE":
            raise RuntimeError("Cancelled.")
        with runtime.service_lock(data):
            require(not (data / "postgres/postmaster.pid").exists(), "PostgreSQL is still active.")
            require(revision(server) == current, "Installed version changed. Retry.")
            swap(root, stage, old)
        print(f"Update installed. Previous files: {old}")
        print("Start ZenPOS normally and verify your branch and stock.")


if __name__ == "__main__":
    default = (Path(os.environ["LOCALAPPDATA"]) / "Programs/ZenPOS Desktop"
               if os.name == "nt" else Path.home() / ".local/opt/zenpos-desktop")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-dir", type=Path, default=default)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        update(args.install_dir.resolve(), Path(__file__).with_name("server-update.zip"), args.check)
    except (OSError, RuntimeError, ValueError, BadZipFile, EOFError) as exc:
        raise SystemExit(f"Update stopped: {exc}") from exc
