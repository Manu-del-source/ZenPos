"""Start the actual packaged native services, login, backup, restart, restore-check."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

bundle = Path(sys.argv[1]).resolve()
resources = bundle / "resources"
python = resources / "runtime" / ("python.exe" if os.name == "nt" else "bin/python3")
manager = resources / "server/runtime.py"


def get_free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


with tempfile.TemporaryDirectory(prefix="zenpos native smoke ") as tmp:
    data = Path(tmp) / "data"
    cmd = [str(python), "-I", "-u", str(manager), "--data", str(data)]
    subprocess.run([*cmd, "status"], check=True)
    cfg = data / ".env"
    http_port, db_port = get_free_port(), get_free_port()
    while db_port == http_port:
        db_port = get_free_port()
    cfg.write_text(cfg.read_text().replace("ZENPOS_HTTP_PORT=18090", f"ZENPOS_HTTP_PORT={http_port}")
                   .replace("ZENPOS_DB_PORT=15432", f"ZENPOS_DB_PORT={db_port}"))
    url = f"http://127.0.0.1:{http_port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def start():
        log = (data / "smoke.log").open("ab", buffering=0)
        server = subprocess.Popen([*cmd, "serve"], stdin=subprocess.PIPE, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline and server.poll() is None:
                try:
                    with opener.open(url + "/healthz/", timeout=3) as r:
                        if json.load(r)["database"] == "ok":
                            return server, log
                except (OSError, ValueError):
                    pass
                time.sleep(1)
            raise RuntimeError("Native server did not become healthy")
        except BaseException:
            stop(server, log)
            raise

    def stop(server, log):
        if server.poll() is None:
            server.stdin.close()
            server.wait(timeout=150)
        log.close()
        print((data / "smoke.log").read_text(errors="replace")[-18000:])
        if server.returncode:
            for path in [data / "logs/postgres.log", *sorted((data / "postgres/log").glob("*.log"))]:
                if path.exists():
                    print(path.read_text(errors="replace")[-3000:])

    server, log = start()
    try:
        for route, expected in [("/", b"assets/"), ("/super-admin", b"assets/"), ("/admin/login/", b"csrfmiddlewaretoken")]:
            request = urllib.request.Request(url + route, headers={"Accept": "text/html"})
            with opener.open(request) as r:
                assert expected in r.read(), route
        # Seed a disposable operator using the restricted runtime DB role.
        # The interactive bootstrap command has its own API regression tests.
        spec = importlib.util.spec_from_file_location("native_runtime", manager)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        instance = module.Runtime(data)
        instance.worker("manage", "shell", "-c",
                        "from django.contrib.auth import get_user_model; "
                        "get_user_model().objects.create_superuser(username='smoke-owner', "
                        "password='Test-only-Strong-2027!', email='')")
        req = urllib.request.Request(url + "/api/v2/auth/login/", data=json.dumps({
            "username": "smoke-owner", "password": "Test-only-Strong-2027!",
        }).encode(), headers={"Content-Type": "application/json"})
        with opener.open(req) as r:
            assert json.load(r).get("access"), "Login token missing"
        subprocess.run([*cmd, "backup"], check=True)
        subprocess.run([*cmd, "verify-restore"], check=True)
    finally:
        stop(server, log)
    server, log = start()
    try:
        with opener.open(url + "/healthz/") as r:
            assert json.load(r)["database"] == "ok"
    finally:
        stop(server, log)
    assert server.returncode == 0, "Server did not shut down cleanly"
    print("Native package server startup, routes, backup, restore rehearsal, shutdown and restart passed.")
