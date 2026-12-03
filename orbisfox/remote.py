"""Friends viewing the map from anywhere: https://<your address>/map behind a Cloudflare login.

How a request gets in:
    friend's browser -> Cloudflare Access (is their email on the list? they sign in once)
    -> Cloudflare Tunnel -> cloudflared on this PC -> OrbisFox's tunnel listener (127.0.0.1 only)
    -> checks the Access login token and that the email is still on the list -> map files

The listener only answers on this PC, so nothing else on your network or the internet can reach it
directly, and no router ports or firewall rules are needed. The friends list lives in OrbisFox's
settings; OrbisFox writes it to Cloudflare whenever it changes, and checks it itself on every request
so removing someone takes effect at once (and they are signed out of Cloudflare too).
"""
import collections
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import accessjwt, cloudflare, net, secret

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CLOUDFLARED_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
DEFAULTS = {"enabled": False, "host": "", "owner": "", "friends": [], "local_port": 8768, "session_hours": 720,
            "ids": {}, "api_token": "", "tunnel_token": "", "team_domain": "", "aud": "", "cloudflared": ""}


class Remote:
    def __init__(self, core):
        self.core = core
        self.httpd = None
        self.proc = None
        self.state = "off"            # off | starting | downloading | connecting | connected | error
        self.message = ""
        self.lines = collections.deque(maxlen=80)
        self.busy = None
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.viewers_path = os.path.join(core.data_dir, "remote-viewers.json")
        try:
            with open(self.viewers_path, encoding="utf-8") as f:
                self.viewers = json.load(f)
        except (OSError, ValueError):
            self.viewers = {}
        self._viewers_saved = time.time()

    # ---------------------------------------------------------------------------- settings
    @property
    def cfg(self):
        return dict(DEFAULTS, **(self.core.settings.get("remote") or {}))

    def _save(self, **changes):
        self.core.settings.update({"remote": changes})

    @property
    def configured(self):
        c = self.cfg
        return bool(c["host"] and c["aud"] and c["team_domain"] and c["tunnel_token"])

    def allowed(self):
        c = self.cfg
        emails = [c["owner"]] + [f.get("email") for f in c["friends"]]
        return [e for i, e in enumerate(emails) if e and e not in emails[:i]]

    def url(self):
        return f"https://{self.cfg['host']}/map/" if self.cfg["host"] else None

    # ---------------------------------------------------------------------------- start / stop
    def start(self):
        if not (self.cfg["enabled"] and self.configured):
            return
        self._start_listener()
        if not (self._thread and self._thread.is_alive()):
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="cloudflared", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        p = self.proc
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    p.kill()
                except OSError:
                    pass
        self.proc = None
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        self._set("off", "")
        self._save_viewers(force=True)

    def _set(self, state, message=None):
        self.state = state
        if message is not None:
            self.message = message
        self.core.hub.publish("remote", self.status())

    def _start_listener(self):
        port = int(self.cfg["local_port"])
        if self.httpd and self.httpd.server_address[1] == port:
            return
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, name="remote-listener", daemon=True).start()

    # ---------------------------------------------------------------------------- cloudflared
    def find_cloudflared(self):
        cands = [self.cfg.get("cloudflared"), shutil.which("cloudflared")]
        if os.name == "nt":
            cands += [os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "cloudflared", "cloudflared.exe"),
                      os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "cloudflared", "cloudflared.exe")]
        cands.append(self._own_exe())
        return next((c for c in cands if c and os.path.isfile(c)), None)

    def _own_exe(self):
        return os.path.join(self.core.data_dir, "cloudflared", "cloudflared.exe" if os.name == "nt" else "cloudflared")

    def _download(self):
        if os.name != "nt":
            raise RuntimeError("Install cloudflared from Cloudflare (it's in most package managers), then try again.")
        dest = self._own_exe()
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        self._set("downloading", "Downloading cloudflared, Cloudflare's tunnel program (about 20 MB)...")
        net.download(CLOUDFLARED_URL, dest + ".part")
        os.replace(dest + ".part", dest)
        self.core.log_app(f"Downloaded cloudflared to {dest}.")
        return dest

    def _kill_leftover(self):
        """A cloudflared left running by an OrbisFox that was closed abruptly."""
        pidfile = os.path.join(self.core.data_dir, "cloudflared.pid")
        try:
            with open(pidfile) as f:
                pid = int(f.read().strip())
        except (OSError, ValueError):
            return
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, creationflags=NO_WINDOW)
            if "cloudflared" in out.stdout.lower():
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
        try:
            os.remove(pidfile)
        except OSError:
            pass

    def _run(self):
        backoff = 5
        self._kill_leftover()
        while not self._stop.is_set():
            try:
                exe = self.find_cloudflared() or self._download()
                token = secret.reveal(self.cfg["tunnel_token"])
            except Exception as e:  # noqa: BLE001
                self._set("error", f"Couldn't start the tunnel: {e}")
                if self._stop.wait(60):
                    break
                continue
            self._set("connecting", "Connecting to Cloudflare...")
            env = dict(os.environ, TUNNEL_TOKEN=token, NO_AUTOUPDATE="true")
            try:
                self.proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "run"], env=env,
                                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            except OSError as e:
                self._set("error", f"Couldn't run cloudflared: {e}")
                if self._stop.wait(60):
                    break
                continue
            with open(os.path.join(self.core.data_dir, "cloudflared.pid"), "w") as f:
                f.write(str(self.proc.pid))
            started = time.time()
            for raw in self.proc.stdout:
                line = raw.decode("utf-8", "replace").rstrip()
                if not line:
                    continue
                self.lines.append(line)
                low = line.lower()
                if "registered tunnel connection" in low or "connection registered" in low:
                    if self.state != "connected":
                        self._set("connected", "")
                        self.core.log_app(f"Friends can now open {self.url()}")
                    backoff = 5
                elif ("unauthorized" in low or "invalid token" in low or "provided tunnel token is not valid" in low):
                    self._set("error", "Cloudflare didn't accept the tunnel token. Run Set up again.")
            self.proc.wait()
            self.proc = None
            if self._stop.is_set():
                break
            if time.time() - started > 120:
                backoff = 5
            self._set("connecting" if self.state != "error" else "error",
                      None if self.state == "error" else f"cloudflared stopped; trying again in {backoff} s.")
            if self._stop.wait(backoff):
                break
            backoff = min(backoff * 2, 120)

    # ---------------------------------------------------------------------------- the request check
    def check(self, headers):
        """(email, None) for a friend signed in through Cloudflare, or (None, reason)."""
        c = self.cfg
        token = headers.get("Cf-Access-Jwt-Assertion")
        if not token:
            for part in (headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "CF_Authorization":
                    token = v
        try:
            claims = accessjwt.verify(token, c["team_domain"], c["aud"])
        except accessjwt.Denied as e:
            return None, str(e)
        except Exception as e:  # noqa: BLE001  (couldn't reach Cloudflare for its keys)
            return None, f"Couldn't check the login right now: {e}"
        email = str(claims.get("email") or "").lower()
        if not email or email not in self.allowed():
            return None, f"{email or 'This login'} isn't on this server's friends list."
        self.viewers[email] = time.time()
        self._save_viewers()
        return email, None

    def _save_viewers(self, force=False):
        if not force and time.time() - self._viewers_saved < 120:
            return
        self._viewers_saved = time.time()
        try:
            with open(self.viewers_path, "w", encoding="utf-8") as f:
                json.dump(self.viewers, f)
        except OSError:
            pass

    # ---------------------------------------------------------------------------- setup and friends
    def _api_token(self, token=None):
        tok = (token or "").strip() or secret.reveal(self.cfg["api_token"])
        if not tok:
            raise ValueError("Paste your Cloudflare API token.")
        return tok

    def setup(self, host, owner, token=None, session_hours=None):
        with self._lock:
            if self.busy:
                raise RuntimeError("Already talking to Cloudflare.")
            self.busy = "Starting..."
        try:
            c = self.cfg
            owner = cloudflare.clean_email(owner)
            host = cloudflare.clean_host(host)
            tok = self._api_token(token)
            hours = int(session_hours or c["session_hours"] or 720)
            emails = [owner] + [f["email"] for f in c["friends"] if f.get("email") != owner]

            def log(msg):
                self.busy = msg
                self.core.hub.publish("remote", self.status())
            out = cloudflare.setup(tok, host, emails, int(c["local_port"]), known=c["ids"], session_hours=hours, log=log)
            self._save(host=out["host"], owner=owner, session_hours=hours, team_domain=out["team_domain"], aud=out["aud"],
                       ids={k: out[k] for k in ("account", "zone", "zone_name", "tunnel", "dns_record", "policy", "app")},
                       api_token=secret.protect(tok), tunnel_token=secret.protect(out["tunnel_token"]), enabled=True,
                       set_up_at=time.time())
            self.core.log_app(f"Cloudflare is set up: friends on the list can open https://{out['host']}/map/")
        finally:
            self.busy = None
        self.stop()
        self.start()
        return self.status()

    def _sync(self):
        """Writes the friends list to the Cloudflare policy."""
        c = self.cfg
        if not c["ids"].get("policy"):
            return
        cf = cloudflare.Client(self._api_token())
        cloudflare.ensure_policy(cf, c["ids"]["account"], self.allowed(), c["ids"]["policy"])

    def add_friend(self, email, name=""):
        email = cloudflare.clean_email(email)
        friends = [f for f in self.cfg["friends"] if f.get("email") != email]
        friends.append({"email": email, "name": str(name or "").strip()[:40], "added": time.time()})
        self._save(friends=friends)
        self._sync()
        return self.status()

    def remove_friend(self, email):
        email = cloudflare.clean_email(email)
        if email == self.cfg["owner"]:
            raise ValueError("That's you. Change your own email by running Set up again.")
        friends = [f for f in self.cfg["friends"] if f.get("email") != email]
        self._save(friends=friends)
        self._sync()
        note = ""
        c = self.cfg
        if c["ids"].get("account"):
            try:
                cloudflare.revoke(cloudflare.Client(self._api_token()), c["ids"]["account"], email)
            except Exception as e:  # noqa: BLE001
                note = f" (Cloudflare didn't sign them out: {e}; OrbisFox refuses them anyway.)"
        self.core.log_app(f"Removed {email} from the map's friends list.{note}")
        return self.status()

    def set_enabled(self, on):
        if on and not self.configured:
            raise ValueError("Set up Cloudflare first.")
        self._save(enabled=bool(on))
        if on:
            self.start()
        else:
            self.stop()
        return self.status()

    def remove_everything(self):
        c = self.cfg
        self.stop()
        problems = []
        if c["ids"]:
            problems = cloudflare.teardown(self._api_token(), c["ids"])
        self.core.settings.update({"remote": None})
        self.core.settings.update({"remote": {"friends": c["friends"], "owner": c["owner"], "host": c["host"]}})
        self.core.log_app("Removed OrbisFox's tunnel, login and DNS record from Cloudflare." +
                          (" Problems: " + "; ".join(problems) if problems else ""))
        return dict(self.status(), problems=problems)

    def status(self):
        c = self.cfg
        friends = [dict(f, last_seen=self.viewers.get(f.get("email"))) for f in c["friends"]]
        return {"configured": self.configured, "enabled": c["enabled"], "host": c["host"], "url": self.url(),
                "owner": c["owner"], "owner_last_seen": self.viewers.get(c["owner"]), "friends": friends,
                "state": self.state if c["enabled"] else "off", "message": self.message, "busy": self.busy,
                "team_domain": c["team_domain"], "session_hours": c["session_hours"],
                "has_api_token": bool(c["api_token"]), "cloudflared": self.find_cloudflared(),
                "log": list(self.lines)[-12:], "permissions": cloudflare.TOKEN_PERMISSIONS,
                "local_map": f"http://127.0.0.1:{self.core.settings['panel'].get('port', 8765)}/map/index.html"}


DENIED_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Not on the list</title><body style="background:#0A1416;color:#E2D3C0;font:18px/1.5 system-ui,sans-serif;
display:grid;place-items:center;min-height:100vh;margin:0"><div style="max-width:440px;padding:24px;text-align:center">
<h1 style="font-size:26px">This map is for friends of the server</h1><p style="color:#8FA3A5">{reason}</p>
<p style="color:#8FA3A5">Ask the server's owner to add your email in OrbisFox, then sign in again:
<a style="color:#4DC4D8" href="/cdn-cgi/access/logout">sign out</a>.</p></div></body>"""


def _handler(remote):
    wm = remote.core.worldmap

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ("/", "/map"):
                return self._send(302, b"", "text/plain", {"Location": "/map/" + (f"?{u.query}" if u.query else "")})
            if not u.path.startswith("/map/"):
                return self._send(404, b"Not found", "text/plain")
            email, reason = remote.check(self.headers)
            if not email:
                page = DENIED_PAGE.replace("{reason}", _html(reason)).encode()
                return self._send(403, page, "text/html; charset=utf-8")
            got = wm.serve_file(u.path[4:])
            if not got:
                return self._send(404, b"Not found", "text/plain")
            body, ctype = got
            cache = "no-cache" if ctype.startswith(("application/json", "text/html")) else "private, max-age=60"
            self._send(200, body, ctype, {"Cache-Control": cache})

        def _send(self, status, body, ctype, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

    return H


def _html(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
