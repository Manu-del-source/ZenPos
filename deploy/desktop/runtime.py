"""Supervise a private native PostgreSQL cluster and the local ZenPOS WSGI app."""
import argparse
import contextlib
import csv
import datetime as dt
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
API = ROOT / "api"
RESOURCES = ROOT.parent
PG = RESOURCES / "pgsql"
WINDOWS = os.name == "nt"


def default_data():
    if WINDOWS:
        return Path(os.environ["LOCALAPPDATA"]) / "ZenPOS-Desktop"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "zenpos-desktop"


def secret_file(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value)


def secure_windows_data(data):
    # PostgreSQL drops the Administrators SID from its Windows token. Give
    # the exact account an explicit ACE before initializing, and do not
    # grant broad access to the password file or database.
    system32 = Path(os.environ["SystemRoot"]) / "System32"
    row = subprocess.check_output([str(system32 / "whoami.exe"), "/user", "/fo", "csv", "/nh"],
                                  text=True, errors="replace")
    sid = next(csv.reader(row.strip().splitlines()))[1]
    if not sid.startswith("S-1-"):
        raise RuntimeError("Could not determine the current Windows account SID.")
    subprocess.run([str(system32 / "icacls.exe"), str(data), "/inheritance:r", "/grant:r",
                    f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"], check=True)


def ensure_config(data):
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    cfg = data / ".env"
    if not cfg.exists():
        if (data / "postgres").exists():
            raise RuntimeError("Database exists but configuration is missing. Restore .env from your protected backup.")
        if WINDOWS:
            secure_windows_data(data)
        secret_file(cfg, (ROOT / "desktop.env.example").read_text(encoding="utf-8") + "\n" +
                    "\n".join(f"{k}={secrets.token_hex(48)}" for k in
                              ("DJANGO_SECRET_KEY", "JWT_SIGNING_KEY", "POSTGRES_OWNER_PASSWORD",
                               "POSTGRES_RUNTIME_PASSWORD")) + "\n")
    sys.path.insert(0, str(ROOT / "vendor"))
    from dotenv import dotenv_values
    values = dotenv_values(cfg, interpolate=False)
    keys = ("DJANGO_SECRET_KEY", "JWT_SIGNING_KEY", "POSTGRES_OWNER_PASSWORD", "POSTGRES_RUNTIME_PASSWORD")
    if any(not values.get(k) or len(values[k]) < 32 for k in keys) or len({values[k] for k in keys}) != 4:
        raise RuntimeError("Missing, short or reused installation secrets. Do not regenerate secrets for an existing database.")
    for key, default in (("ZENPOS_HTTP_PORT", "18090"), ("ZENPOS_DB_PORT", "15432")):
        value = int(values.get(key, default))
        if not 1024 <= value <= 65535:
            raise RuntimeError(f"Invalid {key}")
        values[key] = str(value)
    if values["ZENPOS_HTTP_PORT"] == values["ZENPOS_DB_PORT"]:
        raise RuntimeError("Choose different server and database ports.")
    return values


@contextlib.contextmanager
def service_lock(data):
    with open(data / "server.lock", "a+b") as f:
        if WINDOWS:
            import msvcrt
            f.seek(0)
            if not f.read(1):
                f.write(b"0")
                f.flush()
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as err:
                raise RuntimeError("ZenPOS server is already running.") from err
        else:
            import fcntl
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as err:
                raise RuntimeError("ZenPOS server is already running.") from err
        yield


class Runtime:
    def __init__(self, data):
        # Windows PostgreSQL 16 can fail at initdb/restore on non-ASCII paths
        # (even with UTF-8 database encoding). Fail before creating config or
        # touching a cluster, including when launched without the installer.
        if WINDOWS and (not str(PG.resolve()).isascii() or not str(data.resolve()).isascii()):
            raise RuntimeError("PostgreSQL requires ASCII-only installation and business data paths. "
                               "Use an ASCII-only Windows till profile and installation folder; "
                               "do not move or rename existing business data.")
        self.data = data
        self.config = ensure_config(data)
        self.cluster = data / "postgres"
        self.logs = data / "logs"
        self.logs.mkdir(exist_ok=True, mode=0o777 if WINDOWS else 0o700)
        self.backups = data / "backups"
        self.backups.mkdir(exist_ok=True, mode=0o777 if WINDOWS else 0o700)
        self.port = self.config["ZENPOS_HTTP_PORT"]
        self.dbport = self.config["ZENPOS_DB_PORT"]
        self.url = f"http://127.0.0.1:{self.port}"
        self.stop_event = threading.Event()
        self.server = None

    def env(self, owner=False):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DJANGO_", "POSTGRES_", "PG", "PYTHON", "ZENPOS_", "MPESA_", "EMAIL_", "GOOGLE_", "CORS_", "CSRF_"))
               and k not in {"DATABASE_URL", "FRONTEND_URL"}}
        env.update({k: v for k, v in self.config.items() if v is not None and
                    (k.startswith(("MPESA_", "EMAIL_")) or k in {"DJANGO_SECRET_KEY", "JWT_SIGNING_KEY", "DEFAULT_FROM_EMAIL"})})
        env.update(DJANGO_SETTINGS_MODULE="config.settings", DJANGO_DEBUG="false",
                   ZENPOS_LOOPBACK_HTTP="true", DJANGO_ALLOWED_HOSTS="127.0.0.1",
                   POSTGRES_HOST="127.0.0.1", POSTGRES_PORT=self.dbport, POSTGRES_DB="zenpos",
                   POSTGRES_USER="zenpos" if owner else "zenpos_runtime",
                   POSTGRES_PASSWORD=self.config["POSTGRES_OWNER_PASSWORD" if owner else "POSTGRES_RUNTIME_PASSWORD"],
                   DATABASE_URL="", FRONTEND_URL=self.url,
                   CSRF_TRUSTED_ORIGINS=self.url, CORS_ALLOWED_ORIGINS=self.url,
                   DJANGO_STATIC_ROOT=str(self.data / "staticfiles"),
                   ZENPOS_DESKTOP_FRONTEND=str(ROOT / "frontend"), ZENPOS_HTTP_PORT=self.port,
                   PYTHONUNBUFFERED="1")
        if owner:
            env["POSTGRES_RUNTIME_PASSWORD"] = self.config["POSTGRES_RUNTIME_PASSWORD"]
        return env

    def pg(self, command, *args, check=True, capture=False):
        env = self.env(owner=True)
        env.update(PGHOST="127.0.0.1", PGPORT=self.dbport, PGUSER="zenpos",
                   PGPASSWORD=self.config["POSTGRES_OWNER_PASSWORD"], PGCONNECT_TIMEOUT="5")
        env["PATH"] = str(PG / "bin") + os.pathsep + env.get("PATH", "")
        if not WINDOWS:
            env["LD_LIBRARY_PATH"] = str(PG / "lib")
        return subprocess.run([str(PG / "bin" / (command + (".exe" if WINDOWS else ""))), *map(str, args)],
                              env=env, cwd=ROOT, stdin=subprocess.DEVNULL, check=check, capture_output=capture,
                              text=True, encoding="utf-8", errors="replace")

    def worker_args(self, *args):
        return [sys.executable, "-I", "-B", "-u", str(ROOT / "worker.py"), *args]

    def worker(self, *args, owner=False):
        interactive = args == ("manage", "bootstrap_superuser")
        print(f"{dt.datetime.now().isoformat()} Starting {' '.join(args[:2])}", flush=True)
        subprocess.run(self.worker_args(*args), env=self.env(owner=owner), cwd=API,
                       stdin=None if interactive else subprocess.DEVNULL, check=True)
        print(f"{dt.datetime.now().isoformat()} Finished {' '.join(args[:2])}", flush=True)

    def pg_running(self):
        return self.pg("pg_ctl", "-D", self.cluster, "status", check=False, capture=True).returncode == 0

    def port_available(self, port):
        # A recently closed TCP connection may remain in TIME_WAIT.
        # Detect a listening service; the real server's bind is authoritative.
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", int(port))) == 0:
                raise RuntimeError(f"Local port {port} is occupied. Close the other application or select a different port in .env.")

    def start_db(self):
        if not (self.cluster / "PG_VERSION").exists():
            if self.cluster.exists() and any(self.cluster.iterdir()):
                raise RuntimeError("Incomplete database directory. Preserve it and ask the operator for recovery.")
            self.port_available(self.dbport)
            pwfile = self.data / "init-password"
            if pwfile.exists():
                pwfile.unlink()  # only an interrupted initialization password, never data
            secret_file(pwfile, self.config["POSTGRES_OWNER_PASSWORD"] + "\n")
            try:
                self.pg("initdb", "-D", self.cluster, "-U", "zenpos", "--auth=scram-sha-256",
                        "--encoding=UTF8", "--locale=C", f"--pwfile={pwfile}")
            finally:
                pwfile.unlink(missing_ok=True)
        if (self.cluster / "PG_VERSION").read_text().strip() != "16":
            raise RuntimeError("Unsupported PostgreSQL data version. An explicit migration is required.")
        if not self.pg_running():
            self.port_available(self.dbport)
            # On Windows pg_ctl launches via a restricted cmd.exe token.
            # Let PostgreSQL own its log collector inside the private cluster
            # instead of asking cmd.exe to reopen an elevated process's log.
            output = [] if WINDOWS else ["-l", self.logs / "postgres.log"]
            options = f"-h 127.0.0.1 -p {self.dbport} -c unix_socket_directories="
            if WINDOWS:
                options += " -c logging_collector=on -c log_directory=log"
            self.pg("pg_ctl", "-D", self.cluster, *output, "-w",
                    "-t", "90", "-o", options, "start")
        actual = self.pg("psql", "-X", "-d", "postgres", "-Atc", "SHOW data_directory", capture=True).stdout.strip()
        if Path(actual).resolve() != self.cluster.resolve():
            raise RuntimeError("Unexpected PostgreSQL cluster. Refusing to touch it.")
        exists = self.pg("psql", "-X", "-d", "postgres", "-Atc",
                         "SELECT 1 FROM pg_database WHERE datname='zenpos'", capture=True).stdout.strip()
        if exists != "1":
            self.pg("createdb", "zenpos")

    def backup(self):
        name = dt.datetime.now().strftime("zenpos-%Y%m%d-%H%M%S-") + secrets.token_hex(3) + ".dump"
        target = self.backups / name
        partial = target.with_suffix(".partial")
        try:
            self.pg("pg_dump", "-d", "zenpos", "-Fc", "-f", partial)
            self.pg("pg_restore", "--list", partial, capture=True)
            partial.replace(target)
            print(f"Backup saved: {target}", flush=True)
        finally:
            partial.unlink(missing_ok=True)

    def startup_state(self, version):
        # A restored database or changed login must not reuse stale setup.
        manifest = self.data / "staticfiles/staticfiles.json"
        if not manifest.is_file() or not manifest.stat().st_size:
            return None
        result = self.pg(
            "psql", "-X", "-d", "zenpos", "-Atc",
            "SELECT (SELECT system_identifier FROM pg_control_system()), "
            "(SELECT oid FROM pg_database WHERE datname=current_database()), "
            "(SELECT oid FROM pg_roles WHERE rolname='zenpos_runtime' AND rolcanlogin), "
            "count(*), max(id), max(applied) FROM django_migrations",
            capture=True, check=False,
        )
        fields = result.stdout.strip().split("|")
        if result.returncode or len(fields) != 6 or not all(fields):
            return None
        return json.dumps([version, fields, (self.data / ".env").stat().st_mtime_ns,
                           manifest.stat().st_mtime_ns])

    def prepare(self):
        print("ZENPOS_STAGE database", flush=True)
        self.start_db()
        # Keep a pre-migration dump when switching application builds.
        version = (ROOT / "version.txt").read_text().strip()
        marker = self.data / "version.txt"
        stamp = self.data / "startup-state.json"
        previous = marker.read_text().strip() if marker.exists() else None
        saved = stamp.read_bytes() if stamp.exists() else None
        # Only re-arm after a healthy HTTP response, including on warm starts.
        stamp.unlink(missing_ok=True)
        if previous == version and saved:
            state = self.startup_state(version)
            if state and saved == state.encode():
                print("Reusing verified startup state", flush=True)
                return state
        if previous and previous != version:
            print("ZENPOS_STAGE backup", flush=True)
            self.backup()
        print("ZENPOS_STAGE migrations", flush=True)
        self.worker("manage", "migrate", "--noinput", owner=True)
        print("ZENPOS_STAGE permissions", flush=True)
        self.worker("provision", owner=True)
        print("ZENPOS_STAGE assets", flush=True)
        self.worker("manage", "collectstatic", "--noinput")
        marker.write_text(version + "\n")
        return self.startup_state(version)

    def wait_for_parent(self):
        # Electron owns this pipe. Quit on command or EOF, including launcher crashes.
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            self.stop_event.set()

    def serve(self):
        with service_lock(self.data):
            self.port_available(self.port)
            threading.Thread(target=self.wait_for_parent, daemon=True).start()
            try:
                started = time.monotonic()
                state = self.prepare()
                if self.stop_event.is_set():
                    print("Launcher closed during database preparation.", flush=True)
                    return
                print("ZENPOS_STAGE server", flush=True)
                print(f"{dt.datetime.now().isoformat()} Starting local HTTP server", flush=True)
                self.server = subprocess.Popen(self.worker_args("serve"), env=self.env(), cwd=API,
                                               stdin=subprocess.DEVNULL)
                deadline = time.monotonic() + 90
                while not self.stop_event.is_set():
                    if self.server.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("Local API failed to start; see application logs.")
                    try:
                        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                            self.url + "/healthz/", timeout=2
                        ) as response:
                            if json.load(response).get("database") == "ok":
                                break
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.5)
                if self.stop_event.is_set():
                    return
                if state:
                    try:
                        (self.data / "startup-state.json").write_bytes(state.encode())
                    except OSError as exc:
                        print(f"Startup cache unavailable: {exc}", flush=True)
                print(f"Startup took {time.monotonic() - started:.1f}s", flush=True)
                print("ZENPOS_READY " + self.url, flush=True)
                while not self.stop_event.wait(10):
                    if self.server.poll() is not None:
                        raise RuntimeError("Local API stopped unexpectedly.")
                    today = dt.datetime.now().strftime("zenpos-%Y%m%d")
                    if not any(self.backups.glob(today + "*.dump")):
                        try:
                            self.backup()
                        except Exception as err:
                            print(f"Daily backup failed: {err}", file=sys.stderr, flush=True)
                            self.stop_event.wait(300)
            finally:
                if self.server is not None and self.server.poll() is None:
                    self.server.terminate()
                    try:
                        self.server.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        self.server.kill()
                        self.server.wait()
                if self.pg_running():
                    self.pg("pg_ctl", "-D", self.cluster, "-w", "-t", "90", "-m", "fast", "stop")

    def verify_restore(self, dump):
        # Rehearse in a new randomly named database, no writes to zenpos.
        dump = Path(dump).resolve(strict=True)
        if WINDOWS and not str(dump).isascii():
            raise RuntimeError("Choose a restore-test backup with an ASCII-only local path.")
        name = "zenpos_verify_" + secrets.token_hex(8)
        self.pg("createdb", name)
        try:
            self.pg("pg_restore", "--exit-on-error", "--no-owner", "--no-acl", "-d", name, dump)
            self.pg("psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", name, "-c",
                    "SELECT count(*) FROM django_migrations; SELECT count(*) FROM sales_sale;")
            print("Restore check succeeded. Original database unchanged.", flush=True)
        finally:
            self.pg("dropdb", name)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=default_data())
    parser.add_argument("action", choices=["serve", "bootstrap", "backup", "verify-restore", "status"])
    parser.add_argument("dump", nargs="?")
    args = parser.parse_args()
    rt = Runtime(args.data.resolve())
    if args.action == "serve":
        rt.serve()
    elif args.action == "status":
        print(f"Data: {rt.data}\nURL: {rt.url}\nPostgreSQL running: {rt.pg_running()}")
    else:
        if not rt.pg_running():
            raise RuntimeError("Open ZenPOS Desktop and wait for the login screen first.")
        if args.action == "bootstrap":
            rt.worker("manage", "bootstrap_superuser")
        elif args.action == "backup":
            rt.backup()
        else:
            dumps = sorted(rt.backups.glob("*.dump"))
            if not args.dump and not dumps:
                raise RuntimeError("No backups to test.")
            rt.verify_restore(args.dump or dumps[-1])


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"ZenPOS: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)

