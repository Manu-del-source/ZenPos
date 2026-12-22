#!/usr/bin/env bash
set -euo pipefail
[[ "$(id -u)" != 0 ]] || { echo "Run as the Linux desktop user, never root."; exit 1; }
src="$(cd "$(dirname "$0")" && pwd)"
dest="$HOME/.local/opt/zenpos-desktop"
[[ ! -e "$dest" ]] || { echo "ZenPOS Desktop already exists at $dest. Preserve data and follow the upgrade guide."; exit 1; }
mkdir -p "$(dirname "$dest")" "$HOME/.local/share/applications"
cp -a "$src" "$dest"
# Avoid setuid or root-owned sandboxes in a per-user install. Modern Linux
# distributions must permit unprivileged Chromium user namespaces.
chmod 755 "$dest/chrome-sandbox"
cat > "$HOME/.local/share/applications/zenpos-desktop.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=ZenPOS Desktop
Exec="$dest/zenpos-desktop"
Terminal=false
Categories=Office;Finance;
DESKTOP
chmod 644 "$HOME/.local/share/applications/zenpos-desktop.desktop"
echo "Installed. Open ZenPOS Desktop from the application menu."
echo "Operator: $dest/operator.sh bootstrap"
