"""Local print bridge for a single configured USB ESC/POS queue."""

import argparse
import json
import os
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HOST = "127.0.0.1"
PORT = 17843


def receipt_bytes(text, copies, cut):
    if not isinstance(text, str) or not text.strip() or len(text) > 65536:
        raise ValueError
    if type(copies) is not int or copies not in (1, 2, 3):
        raise ValueError
    # Only the locally configured bridge can issue printer commands.
    safe = "".join(c if c == "\n" or " " <= c <= "~" else "?" for c in text)
    return (b"\x1b@" + safe.encode("ascii") + b"\n\n\n\n" + (b"\x1dV\x00" if cut else b"")) * copies


def submit(printer, data):
    if os.name != "nt":
        subprocess.run(["lp", "-d", printer, "-o", "raw"], input=data,
                       check=True, timeout=10, capture_output=True)
        return
    import win32print

    handle = win32print.OpenPrinter(printer)
    try:
        win32print.StartDocPrinter(handle, 1, ("ZenPOS", None, "RAW"))
        try:
            win32print.StartPagePrinter(handle)
            if win32print.WritePrinter(handle, data) != len(data):
                raise OSError("Incomplete job")
            win32print.EndPagePrinter(handle)
            win32print.EndDocPrinter(handle)
        except Exception:
            win32print.AbortPrinter(handle)
            raise
    finally:
        win32print.ClosePrinter(handle)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass  # Never log receipt contents or credentials.

    def reply(self, status, trusted=True):
        self.send_response(status)
        if trusted:
            self.send_header("Access-Control-Allow-Origin", self.server.origin)
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def allowed(self):
        return (self.path in ("/check", "/print")
                and self.headers.get("Host") == "%s:%d" % self.server.server_address
                and self.headers.get("Origin") == self.server.origin)

    def do_OPTIONS(self):
        ok = self.allowed()
        self.reply(204 if ok else 403, ok)

    def do_POST(self):
        if not self.allowed():
            return self.reply(403, False)
        auth = self.headers.get("Authorization", "")
        if not secrets.compare_digest(auth.encode(), b"Bearer " + self.server.token.encode()):
            return self.reply(401)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 262144 or self.headers.get_content_type() != "application/json":
                raise ValueError
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or body.get("printer") != self.server.printer:
                return self.reply(409)
            if self.path == "/check":
                return self.reply(204)
            data = receipt_bytes(body.get("text"), body.get("copies"), self.server.cut)
        except (ValueError, RecursionError):
            return self.reply(400)
        try:
            submit(self.server.printer, data)
        except Exception:
            return self.reply(503)
        self.reply(204)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--printer", required=True)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--cut", action="store_true")
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if (not url.hostname or url.username is not None or args.origin != f"{url.scheme}://{url.netloc}"
            or not (url.scheme == "https" or
                    (url.scheme == "http" and url.hostname in ("localhost", HOST)))):
        parser.error("Use the exact ZenPOS origin without path or trailing slash.")
    if not args.printer.strip():
        parser.error("Specify an installed printer queue.")
    key = Path.home() / ".zenpos-usb-key"
    if not key.exists():
        with os.fdopen(os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    with HTTPServer((HOST, PORT), Handler) as server:
        server.origin = args.origin
        server.printer = args.printer
        server.cut = args.cut
        server.token = key.read_text().strip()
        if len(server.token) < 32:
            parser.error("Invalid pairing key file.")
        print("Listening for", args.origin, "on", server.server_address, "for", args.printer)
        print("Pairing key stored in", key)
        server.serve_forever()


if __name__ == "__main__":
    main()
