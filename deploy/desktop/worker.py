"""Native runtime worker. The API only receives restricted runtime DB credentials."""
import os
from pathlib import Path
import runpy
import sys

root = Path(__file__).resolve().parent
sys.path[:0] = [str(root / "api"), str(root / "vendor")]
os.chdir(root / "api")
action = sys.argv[1]
if action == "manage":
    sys.argv = ["manage.py", *sys.argv[2:]]
    runpy.run_path(str(root / "api" / "manage.py"), run_name="__main__")
elif action == "provision":
    runpy.run_path(str(root / "api" / "provision_runtime.py"), run_name="__main__")
elif action == "serve":
    import faulthandler
    print("Loading Django WSGI application", flush=True)
    faulthandler.dump_traceback_later(45, repeat=False)
    from config.wsgi import application
    from waitress import serve
    from whitenoise import WhiteNoise

    # WhiteNoise serves assets, then this fallback serves client-side routes.
    # The reserved Django routes (including receipts/admin static files) never
    # receive the SPA, even for missing endpoints.
    dist = Path(os.environ["ZENPOS_DESKTOP_FRONTEND"])
    index = (dist / "index.html").read_bytes()
    reserved = {"api", "admin", "static", "healthz", "callbacks", "assets"}

    def fallback(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        top = path.lstrip("/").split("/", 1)[0]
        if (top not in reserved and environ["REQUEST_METHOD"] in {"GET", "HEAD"}
                and ("text/html" in environ.get("HTTP_ACCEPT", "") or path == "/")):
            start_response("200 OK", [("Content-Type", "text/html; charset=utf-8"),
                                      ("Content-Length", str(len(index))), ("Cache-Control", "no-store"),
                                      ("X-Content-Type-Options", "nosniff")])
            return [index] if environ["REQUEST_METHOD"] == "GET" else []
        return application(environ, start_response)

    faulthandler.cancel_dump_traceback_later()
    serve(WhiteNoise(fallback, root=str(dist), index_file=False), host="127.0.0.1",
          port=int(os.environ["ZENPOS_HTTP_PORT"]), threads=4)
else:
    raise SystemExit("Unknown native worker action")
