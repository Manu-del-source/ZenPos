#!/usr/bin/env bash
# Personal preparation on Fedora. Keep vendor installers off the repository.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p Dependencies
cd Dependencies
curl -fsSL --retry 3 https://api.github.com/repos/microsoft/WSL/releases/latest -o release.json
url=$(python3 -c 'import json
a, = [a for a in json.load(open("release.json"))["assets"] if a["name"].lower().endswith(".x64.msi")]
assert a["browser_download_url"].startswith("https://github.com/microsoft/WSL/releases/download/")
print(a["browser_download_url"])')
curl -fL --retry 3 "$url" -o WSL-x64.msi
curl -fL --retry 3 'https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe' -o DockerDesktopInstaller.exe
sha256sum WSL-x64.msi DockerDesktopInstaller.exe > SHA256SUMS
