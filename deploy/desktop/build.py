"""Build a native x64 desktop distribution on its target OS (online build host only)."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "deploy" / "desktop"
WINDOWS = os.name == "nt"
ELECTRON = "45.8.2"
POSTGRES = "16.16"
EDB_SHA = "0e826c1a89861d42ebd2cbbb39a98a6ee500e5a4777851b28649351813a9dd96"


def run(*args, cwd=ROOT, env=None):
    subprocess.run(list(map(str, args)), cwd=cwd, env=env, check=True)


def download(url, dest, digest=None):
    print(f"Downloading {url}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "ZenPOS-desktop-build"})
    with urllib.request.urlopen(request, timeout=120) as response, dest.open("wb") as output:
        shutil.copyfileobj(response, output)
    if digest:
        with dest.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise RuntimeError(f"Checksum mismatch: {dest.name}")


def extract_tar(src, dest):
    with tarfile.open(src) as tar:
        tar.extractall(dest, filter="data")


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=False)
    work = out / "work"
    work.mkdir()
    bundle = out / "bundle"
    bundle.mkdir()
    asset = f"electron-v{ELECTRON}-{'win32' if WINDOWS else 'linux'}-x64.zip"
    url = f"https://github.com/electron/electron/releases/download/v{ELECTRON}/"
    sums = work / "electron-sha256.txt"
    download(url + "SHASUMS256.txt", sums)
    digest = next(line.split()[0] for line in sums.read_text().splitlines()
                  if line.split()[-1].lstrip("*") == asset)
    archive = work / asset
    download(url + asset, archive, digest)
    if WINDOWS:
        with zipfile.ZipFile(archive) as z:
            z.extractall(bundle)
        (bundle / "electron.exe").rename(bundle / "ZenPOS.exe")
    else:
        run("unzip", "-q", archive, "-d", bundle)
        (bundle / "electron").rename(bundle / "zenpos-desktop")
    resources = bundle / "resources"
    app = resources / "app"
    app.mkdir(parents=True)
    for file in ("main.cjs", "package.json"):
        shutil.copy2(HERE / file, app / file)
    (resources / "default_app.asar").unlink(missing_ok=True)

    server = resources / "server"
    server.mkdir()
    for file in ("runtime.py", "worker.py", "desktop.env.example"):
        shutil.copy2(HERE / file, server / file)
    manifest = ROOT / ".desktop-source-version"
    if manifest.exists():
        # CI source job exported only tracked files on Linux. Checkout of the
        # legacy repository itself is not portable to NTFS.
        rev = manifest.read_text().strip()
        shutil.copytree(ROOT / "apps/api", server / "api")
    else:
        rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        api_archive = work / "api.tar"
        run("git", "archive", "--format=tar", f"--output={api_archive}", "HEAD", "apps/api")
        extract_tar(api_archive, work)
        shutil.move(str(work / "apps/api"), str(server / "api"))
    (server / "version.txt").write_text(rev + "\n")

    # An entire relocatable Python runtime plus wheel dependencies, no
    # pyinstaller heuristics, external Python, pip or network on the till.
    env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(work / "managed-python"), "UV_PYTHON_BIN_DIR": str(work / "python-bin")}
    run("uv", "python", "install", "3.13", env=env)
    python = Path(subprocess.check_output(["uv", "python", "find", "--managed-python", "3.13"],
                                         cwd=ROOT, env=env, text=True).strip())
    shutil.copytree(python.parent if WINDOWS else python.parent.parent, resources / "runtime", symlinks=False)
    runtime = resources / "runtime" / ("python.exe" if WINDOWS else "bin/python3")
    run("uv", "pip", "install", "--python", runtime, "--target", server / "vendor",
        *(["--link-mode", "copy"] if WINDOWS else []), "--requirement", server / "api/requirements/base.txt", "waitress>=3.0.2,<4", "tzdata")
    run(runtime, "-I", "-B", "-c", "import ssl, sqlite3, sys; print(sys.version)")

    npm = "npm.cmd" if WINDOWS else "npm"
    run(npm, "ci", cwd=ROOT / "frontend")
    run(npm, "run", "build", cwd=ROOT / "frontend", env={
        **os.environ, "VITE_LOCAL_TILL": "true", "VITE_API_BASE_URL": "/api/v2",
        "VITE_GOOGLE_CLIENT_ID": "", "VITE_PRIVACY_OPERATOR_NAME": os.environ.get("VITE_PRIVACY_OPERATOR_NAME", "ZenPOS Desktop"),
        "VITE_PRIVACY_CONTACT_EMAIL": os.environ.get("VITE_PRIVACY_CONTACT_EMAIL", "pilot@localhost.invalid"),
    })
    shutil.copytree(ROOT / "frontend/dist", server / "frontend")

    pg = resources / "pgsql"
    if WINDOWS:
        # A one-shot local print worker, without a listener or external Python.
        shutil.copy2(HERE / "preload.cjs", app)
        bridge = resources / "usb"
        bridge.mkdir()
        shutil.copy2(ROOT / "deploy/usb/zenpos_usb.py", bridge)
        shutil.copy2(HERE / "print_job.py", bridge)
        run("uv", "pip", "install", "--python", runtime, "--target", bridge / "vendor",
            "--link-mode", "copy", "pywin32==311")
        run(runtime, "-I", "-B", bridge / "print_job.py", "--self-test")
        filename = f"postgresql-{POSTGRES}-4-windows-x64-binaries.zip"
        archive = work / filename
        download("https://get.enterprisedb.com/postgresql/" + filename, archive, EDB_SHA)
        with zipfile.ZipFile(archive) as z:
            z.extractall(work / "edb")
        source = work / "edb/pgsql"
        pg.mkdir()
        for directory in ("bin", "lib", "share"):
            shutil.move(str(source / directory), str(pg / directory))
        for child in source.iterdir():
            if child.is_file():
                shutil.copy2(child, pg / child.name)
        # App-local Microsoft redistributable CRT: a clean offline till must
        # not rely on Visual Studio or a system-wide VC++ redist installation.
        # Only use the redistributable directory, never System32 DLL copies.
        vswhere = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
        installations = subprocess.check_output([str(vswhere), "-all", "-products", "*",
                                                 "-property", "installationPath"], text=True).splitlines()
        candidates = [folder for installation in installations
                      for folder in (Path(installation) / "VC/Redist/MSVC").glob("*/x64/Microsoft.VC*.CRT")
                      if (folder / "msvcp140.dll").is_file() and (folder / "vcruntime140.dll").is_file()]
        if not candidates:
            raise RuntimeError("Missing x64 Visual C++ redistributable files on Windows build host")
        crt = max(candidates, key=lambda p: tuple(int(n) for n in p.parents[1].name.split(".")))
        print(f"Bundling app-local CRT from {crt}", flush=True)
        for dll in crt.glob("*.dll"):
            for dest in (bundle, resources / "runtime", pg / "bin"):
                # Preserve a runtime DLL already supplied by the upstream binary.
                if not (dest / dll.name).exists():
                    shutil.copy2(dll, dest / dll.name)
        shutil.copy2(HERE / "verify_bundle.py", bundle)
        shutil.copy2(HERE / "Operator-ZenPOS.bat", bundle)
    else:
        filename = f"postgresql-{POSTGRES}.tar.bz2"
        archive = work / filename
        url = f"https://ftp.postgresql.org/pub/source/v{POSTGRES}/{filename}"
        sums = work / "postgres.sha256"
        download(url + ".sha256", sums)
        download(url, archive, sums.read_text().split()[0])
        extract_tar(archive, work)
        source = work / f"postgresql-{POSTGRES}"
        run("./configure", "--prefix=/opt/zenpos-postgres", "--without-icu",
            "--without-readline", "--without-openssl", cwd=source)
        run("make", "-j4", cwd=source)
        install = work / "pg-install"
        run("make", f"DESTDIR={install}", "install", cwd=source)
        shutil.move(str(install / "opt/zenpos-postgres"), str(pg))
        shutil.copy2(source / "COPYRIGHT", pg)
        for file in ("install.sh", "operator.sh"):
            shutil.copy2(HERE / file, bundle)
            (bundle / file).chmod(0o755)

    shutil.copy2(HERE / "README.md", bundle / "README.md")
    print(f"Native distribution: {bundle}", flush=True)


if __name__ == "__main__":
    main()

