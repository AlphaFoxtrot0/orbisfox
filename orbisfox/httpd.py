"""The panel's web server: serves the UI, a JSON API and a live event stream (Server-Sent Events).

Security model (devices.py has the details)
- By default the panel listens on 127.0.0.1 only. That is not proof of anything: an SSH tunnel or a
  proxy also arrives from 127.0.0.1. So every API call must carry a session token in the
  X-OrbisFox-Token header (the event stream and downloads, which cannot set headers, take it as
  ?token=); cross-site pages cannot add that header.
- Tokens go to trusted devices only: the panel password plus a code shown on the server PC. The app
  window on the server PC gets in with a one-use ticket instead.
- Loopback clients must also use a loopback Host name (stops DNS rebinding).
"""
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import queue
import secrets
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__
from .devices import Devices, Refused

# What to type on the server PC, in a sentence.
COMMAND = "sudo orbisfox" if os.environ.get("ORBISFOX_SERVICE") else "python -m orbisfox"
WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")


class ApiError(Exception):
    def __init__(self, status, message, needs=None):
        super().__init__(message)
        self.status = status
        self.needs = needs     # "unlock": the panel asks for a code from the server PC and tries again


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
    return h, salt


class Router:
    def __init__(self):
        self.routes = {}

    def add(self, method, path, fn):
        self.routes[(method, path)] = fn

    def get(self, path):
        return lambda fn: (self.add("GET", path, fn), fn)[1]

    def post(self, path):
        return lambda fn: (self.add("POST", path, fn), fn)[1]


class PanelServer:
    def __init__(self, core, router):
        self.core = core
        self.router = router
        self.devices = core.devices = Devices(core)
        core.panel = self
        self.httpd = None

    def is_loopback(self, ip):
        try:
            return ipaddress.ip_address(ip.split("%")[0]).is_loopback
        except ValueError:
            return False

    def start(self, port, lan):
        host = "0.0.0.0" if lan else "127.0.0.1"
        panel = self

        class Handler(_Handler):
            server_ref = panel

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self.map_key()
        self.devices.write_key()    # only now: a second OrbisFox that can't have the port must not replace it
        threading.Thread(target=self.httpd.serve_forever, name="http", daemon=True).start()
        return self.httpd.server_address

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def check_password(self, who, password):
        self.devices.attempt(who)
        p = self.core.settings["panel"]
        if not p.get("password_hash"):
            raise ApiError(403, "No panel password is set yet. On the server PC, open OrbisFox from its shortcut and "
                                f"set one in Settings, or run: {COMMAND} --set-password")
        h, _ = hash_password(str(password or ""), p["salt"])
        if not hmac.compare_digest(h, p["password_hash"]):
            self.core.log_app(f"Wrong panel password from {who}.", level="warn")
            raise ApiError(401, "Wrong password.")
        self.devices.passed(who)

    def map_key(self, new=False):
        key = self.core.settings["panel"].get("map_key")
        if new or not key:
            key = secrets.token_urlsafe(18)
            self.core.settings.update({"panel": {"map_key": key}})
        return key

    def set_password(self, password):
        if len(password) < 8:
            raise ApiError(400, "Use at least 8 characters.")
        h, salt = hash_password(password)
        self.core.settings.update({"panel": {"password_hash": h, "salt": salt}})
        self.core.log_app("The panel password was changed.")

    def local_command(self, body):
        """What a command on the server PC can ask for; it proved itself with panel.key."""
        do = body.get("do")
        if do == "ticket":
            return {"ticket": self.devices.ticket()}
        if do == "unlock":
            return {"code": self.devices.unlock_code()}
        if do == "devices":
            return self.devices.list(codes=True)
        if do == "revoke":
            return {"name": self.devices.revoke(body.get("id"))}
        if do == "password":
            return self.set_password(str(body.get("password") or ""))
        raise ApiError(400, "Unknown command.")


class _Handler(BaseHTTPRequestHandler):
    server_ref: PanelServer = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    # -- helpers ---------------------------------------------------------------------------
    @property
    def panel(self):
        return self.server_ref

    def _client_ip(self):
        return self.client_address[0]

    def _host_ok(self):
        """Loopback clients must address us by a loopback name (stops DNS rebinding)."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
        if self.panel.is_loopback(self._client_ip()):
            return host in LOOPBACK_HOSTS
        return self.panel.core.settings["panel"].get("lan", False)

    def _send(self, status, body=b"", ctype="application/json", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        if self.command == "POST" and not self._body_read:
            # Turned away before its body was read: what is left would be taken for the next request.
            self.close_connection = True
            self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                             "connect-src 'self'; frame-ancestors 'self'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, default=str).encode())

    def _session(self, query):
        return self.panel.devices.session(self.headers.get("X-OrbisFox-Token") or (query.get("token") or [""])[0])

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ApiError(413, "Request too large.")
        raw = self.rfile.read(n) if n else b""
        self._body_read = True
        if not raw:
            return {}
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise ApiError(400, "Body must be a JSON object.")
        return body

    # -- verbs -----------------------------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method):
        self._body_read = False
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        try:
            if not self._host_ok():
                raise ApiError(403, "Forbidden host.")
            if path.startswith("/map/") or path == "/map":
                # The explored-map website (viewer + tiles) from OrbisFox's map folder. It shows where
                # players are, so the link carries a key. The key is part of the path because the page's
                # own relative links keep it; it opens the map only, so OBS can use it unattended.
                key, _, rest = path[5:].partition("/")
                if not hmac.compare_digest(key.encode(), self.panel.map_key().encode()):
                    raise ApiError(401, "Open the map from the OrbisFox panel. For OBS, copy the link from Settings, World map.")
                got = self.panel.core.worldmap.serve_file("/" + rest)
                if not got:
                    raise ApiError(404, "Not found.")
                return self._send(200, got[0], got[1], {"Cache-Control": "no-cache"})
            if not path.startswith("/api/"):
                if method != "GET":
                    raise ApiError(405, "Method not allowed.")
                return self._static(path)
            ip = self._client_ip()
            dv = self.panel.devices
            if path == "/api/hello":   # unauthenticated: is OrbisFox here, and has it a password?
                return self._json(200, {"app": "OrbisFox", "command": COMMAND,
                                        "password": bool(self.panel.core.settings["panel"].get("password_hash"))})
            if path == "/api/local" and method == "POST":
                if not (self.panel.is_loopback(ip) and dv.is_key(self.headers.get("X-OrbisFox-Key"))):
                    raise ApiError(401, "Only for commands on the server PC.")
                return self._json(200, self.panel.local_command(self._body()) or {"ok": True})
            if path == "/api/login" and method == "POST":
                body = self._body()
                self.panel.check_password(ip, body.get("password"))
                return self._json(200, dv.password_ok(body.get("name"), ip, body.get("device"), body.get("secret")))
            if path == "/api/pair" and method == "POST":
                body = self._body()
                return self._json(200, dv.pair(body.get("pair"), body.get("code")))
            if path == "/api/session" and method == "POST":
                body = self._body()
                if body.get("ticket"):
                    if not self.panel.is_loopback(ip):
                        raise ApiError(401, "Sign in required.")
                    return self._json(200, dv.use_ticket(body["ticket"], body.get("name"), ip, body.get("device"), body.get("secret")))
                return self._json(200, {"token": dv.resume(body.get("device"), body.get("secret"), ip)})
            sess = self._session(query)
            if not sess:
                if path == "/api/events" and "v" not in query and self.panel.is_loopback(ip):
                    return self._reload_old_page()
                raise ApiError(401, "Sign in required.")
            if path == "/api/events":
                return self._events(sess["token"], query)
            fn = self.panel.router.routes.get((method, path))
            if not fn:
                raise ApiError(404, "No such endpoint.")
            body = self._body() if method == "POST" else {}
            query["_local"] = ["1" if sess["local"] else ""]
            query["_session"] = [sess]
            result = fn(self.panel.core, body, query)
            if isinstance(result, tuple) and len(result) == 3 and result[0] == "file":
                return self._file(result[1], result[2])
            if isinstance(result, tuple) and len(result) == 3 and result[0] == "bytes":
                return self._send(200, result[1], result[2], {"Cache-Control": "max-age=30"})
            return self._json(200, result if result is not None else {"ok": True})
        except ApiError as e:
            self._json(e.status, dict({"error": str(e)}, **({"needs": e.needs} if e.needs else {})))
        except Refused as e:
            self._json(e.status, {"error": str(e)})
        except (ValueError, RuntimeError, FileNotFoundError, PermissionError) as e:
            self._json(400, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001 - report, never crash the panel
            traceback.print_exc()
            try:
                self._json(500, {"error": f"{type(e).__name__}: {e}"})
            except OSError:
                pass

    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.realpath(os.path.join(WEB_DIR, path.lstrip("/")))
        if not full.startswith(os.path.realpath(WEB_DIR) + os.sep) or not os.path.isfile(full):
            raise ApiError(404, "Not found.")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            body = f.read()
        self._send(200, body, ctype)

    def _file(self, path, download_name):
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _reload_old_page(self):
        """A window left open since before 1.4 asks for events with a token that no longer exists and
        would retry forever. Seeing a new version makes it reload into the new sign-in."""
        snap = json.dumps({"app": {"version": __version__}})
        self._send(200, f"event: snapshot\ndata: {snap}\n\n".encode(), "text/event-stream; charset=utf-8")

    def _events(self, token, query):
        core = self.panel.core
        window = ((query or {}).get("window") or [""])[0][:64] or None
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = core.hub.subscribe(window)
        try:
            snap = core.snapshot()
            snap["windows"] = core.hub.windows
            snap = json.dumps(snap, default=str)
            self.wfile.write(f"event: snapshot\ndata: {snap}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    kind, data = q.get(timeout=15)
                except queue.Empty:
                    kind = None
                if not self.panel.devices.session(token):    # revoked, or its trust ended
                    break
                if kind:
                    chunk = f"event: {kind}\ndata: {data}\n\n"
                    # batch whatever else is waiting, to keep busy consoles cheap
                    for _ in range(200):
                        try:
                            kind, data = q.get_nowait()
                        except queue.Empty:
                            break
                        chunk += f"event: {kind}\ndata: {data}\n\n"
                    self.wfile.write(chunk.encode())
                else:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            core.hub.unsubscribe(q)
            self.close_connection = True
