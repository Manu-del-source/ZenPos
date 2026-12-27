"""Build an offline update after npm run build, from the repository root."""
import hashlib
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    version = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip()
    package = out / "server-update.zip"
    with ZipFile(package, "w", ZIP_DEFLATED) as z:
        for path in subprocess.check_output(["git", "ls-files", "-z", "apps/api"]).decode().split("\0"):
            if path:
                z.write(path, path.removeprefix("apps/"))
        dist = Path("frontend/dist")
        if not (dist / "index.html").is_file():
            raise RuntimeError("Build frontend before packaging")
        for path in dist.rglob("*"):
            if path.is_file():
                z.write(path, "frontend/" + path.relative_to(dist).as_posix())
        z.writestr("version.txt", version + "\n")
        for name in ("main.cjs", "package.json", "runtime.py", "worker.py"):
            z.write(HERE / name, "compat/" + name)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    script = (HERE / "apply_cashier_update.py").read_text().replace("@PAYLOAD_SHA256@", digest)
    (out / "apply_update.py").write_text(script)
    (out / "SHA256SUMS").write_text(digest + "  server-update.zip\n")
    (out / "Update-ZenPOS.cmd").write_text(r'''@echo off
setlocal
"%LOCALAPPDATA%\Programs\ZenPOS Desktop\resources\runtime\python.exe" -I -B "%~dp0apply_update.py" %*
set "result=%errorlevel%"
pause
exit /b %result%
''', newline="\r\n")
    (out / "update.sh").write_text('''#!/bin/sh
exec "$HOME/.local/opt/zenpos-desktop/resources/runtime/bin/python3" -I -B "$(dirname "$0")/apply_update.py" "$@"
''')
    (out / "README.txt").write_text((HERE / "README.md").read_text().split("### Offline application updates")[-1])


if __name__ == "__main__":
    build(Path(sys.argv[1]))
