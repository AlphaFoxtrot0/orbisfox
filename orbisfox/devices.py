"""Who may use the panel: trusted devices, sign-in codes and the server PC itself.

Every connection has to prove itself, including ones from 127.0.0.1: an SSH tunnel or a proxy makes
another computer's traffic look local, so the address alone says nothing.

- A new device gives the panel password, then a code that only the server PC shows (in an OrbisFox
  window there, or with `python -m orbisfox --device-code`). It gets a secret of its own, which signs
  it in again by itself after a dropped connection or a restart. Only a hash of the secret is kept.
- Trust lasts `panel.trust_days`. Running out never interrupts a device that is in use: one seen in
  the last 24 hours keeps working for up to 7 more days. Renewing takes only the password.
- The server PC proves itself with panel.key, a file only the account running OrbisFox can read.
  OrbisFox's own window there gets in with a one-use ticket.
- Settings that decide what runs on the server PC need its approval: a session from there, or a code
  from `python -m orbisfox --unlock`, which opens them for 15 minutes.
"""
import hashlib
import hmac
import os
import secrets
import threading
import time

from . import storage

DAY = 86400
IN_USE_S = DAY              # a device seen this recently is not interrupted by its expiry date ...
HARD_STOP_S = 7 * DAY       # ... until this long after it
REMIND_S = 7 * DAY
FORGET_S = 90 * DAY         # expired devices are dropped from the list after this
CODE_S = 600
TICKET_S = 60
UNLOCK_S = 900
SAVE_EVERY_S = 300
MAX_PENDING = 5
CODE_TRIES = 5
KEY_FILE = "panel.key"


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _hash(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def _clean(name):
    name = "".join(c for c in str(name or "") if c.isprintable()).strip()
    return name[:40] or "Unnamed device"


def new_code():
    n = f"{secrets.randbelow(10 ** 8):08d}"
    return f"{n[:4]}-{n[4:]}"


def _same_code(a, b):
    digits = "".join(c for c in str(b or "") if c in "0123456789")
    return hmac.compare_digest(a.replace("-", ""), digits)


def read_key(data_dir):
    """The running OrbisFox's key, for a command on the server PC. None when it can't be read."""
    try:
        with open(os.path.join(data_dir, KEY_FILE), encoding="ascii") as f:
            return f.read().strip() or None
    except (OSError, ValueError):
        return None


class Devices:
    def __init__(self, core):
        self.core = core
        self.path = os.path.join(core.data_dir, "devices.json")
        self.key = secrets.token_urlsafe(32)
        self._lock = threading.RLock()
        self._sessions = {}   # token -> {"device": id, "unlocked": time it ends}
        self._pending = {}    # id -> a device waiting for its code
        self._tickets = {}    # one-use ticket -> expiry
        self._unlock = None   # {"code", "expires"}
        self._fails = {}      # who -> [count, first time]
        self._saved_at = 0
        self._devices = {}
        try:
            saved = storage.read_json(self.path, None)
        except storage.Unreadable as e:
            saved = None
            core.log_app(f"The list of trusted devices couldn't be read, so they must sign in again. {e}", level="warn")
        if isinstance(saved, dict):
            now = time.time()
            self._devices = {k: d for k, d in saved.items()
                             if isinstance(d, dict) and d.get("hash") and d.get("expires", 0) + FORGET_S > now}

    def write_key(self):
        path = os.path.join(self.core.data_dir, KEY_FILE)
        try:
            os.remove(path)     # so the permissions below always apply
        except FileNotFoundError:
            pass
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(self.key)

    def is_key(self, key):
        return bool(key) and hmac.compare_digest(self.key.encode(), str(key).encode())

    # ---------------------------------------------------------------------------- guessing
    def attempt(self, who):
        """Counts a try before it is checked, so parallel guesses can't slip past the limit."""
        with self._lock:
            now = time.time()
            for k in [k for k, v in self._fails.items() if now - v[1] > 600]:
                del self._fails[k]
            f = self._fails.setdefault(who, [0, now])
            if f[0] >= 8:
                raise Refused(429, "Too many attempts. Try again in a few minutes.")
            f[0] += 1

    def passed(self, who):
        with self._lock:
            self._fails.pop(who, None)

    # ---------------------------------------------------------------------------- devices
    def _save(self):
        self._saved_at = time.time()
        storage.write_json(self.path, self._devices, backup=True, indent=2)

    def _lasts(self):
        try:
            days = int(self.core.settings["panel"].get("trust_days") or 30)
        except (TypeError, ValueError):
            days = 30
        return max(1, min(365, days)) * DAY

    @staticmethod
    def _usable(d, now):
        if now <= d["expires"]:
            return True
        return now - d["last_seen"] <= IN_USE_S and now <= d["expires"] + HARD_STOP_S

    def _add(self, name, kind, ip):
        did, secret, now = secrets.token_hex(8), secrets.token_urlsafe(32), time.time()
        self._devices[did] = {"name": _clean(name), "kind": kind, "hash": _hash(secret), "created": now,
                              "expires": now + self._lasts(), "last_seen": now, "ip": ip}
        self._save()
        return did, secret

    def _match(self, did, secret):
        d = self._devices.get(str(did or ""))
        return d if d and hmac.compare_digest(d["hash"], _hash(str(secret or ""))) else None

    def _open(self, did):
        token = secrets.token_urlsafe(32)
        self._sessions[token] = {"device": did, "unlocked": 0}
        mine = [t for t, s in self._sessions.items() if s["device"] == did]
        for t in mine[:-20]:    # an old page's session; its device can simply open another
            del self._sessions[t]
        return token

    def _changed(self):
        self.core.hub.publish("devices", {})   # no details: codes are for the server PC only

    # ---------------------------------------------------------------------------- signing in
    def resume(self, did, secret, ip):
        """A trusted device coming back by itself."""
        with self._lock:
            d = self._match(did, secret)
            now = time.time()
            if not d:
                raise Refused(401, "This device isn't trusted. Sign in again.")
            if not self._usable(d, now):
                raise Refused(401, "This device's sign-in has run out. Enter the panel password to renew it.")
            d["last_seen"], d["ip"] = now, ip
            self._save()
            return self._open(did)

    def password_ok(self, name, ip, did=None, secret=None):
        """After the right password: a known device is renewed, a new one waits for its code."""
        with self._lock:
            d = self._match(did, secret)
            now = time.time()
            if d:
                d.update(last_seen=now, expires=now + self._lasts(), ip=ip)
                self._save()
                self.core.log_app(f"Renewed the sign-in of {d['name']}.")
                self._changed()
                return {"token": self._open(did)}
            self._drop_old()
            if len(self._pending) >= MAX_PENDING:
                raise Refused(429, "Too many devices are waiting for a code. Try again in 10 minutes.")
            pid = secrets.token_urlsafe(16)
            self._pending[pid] = {"name": _clean(name), "ip": ip, "code": new_code(), "expires": now + CODE_S, "tries": 0}
        self.core.log_app(f"{_clean(name)} ({ip}) gave the panel password and is waiting for its code. If that isn't "
                          "you, change the password.", level="warn")
        self._changed()
        return {"pair": pid}

    def _drop_old(self):
        now = time.time()
        self._pending = {k: p for k, p in self._pending.items() if p["expires"] > now}
        self._tickets = {k: t for k, t in self._tickets.items() if t > now}

    def pair(self, pid, code):
        with self._lock:
            self._drop_old()
            p = self._pending.get(str(pid or ""))
            if not p:
                raise Refused(410, "That code has run out. Enter the password again for a new one.")
            p["tries"] += 1
            if not _same_code(p["code"], code):
                if p["tries"] >= CODE_TRIES:
                    del self._pending[pid]
                    self.core.log_app(f"{p['name']} ({p['ip']}) entered too many wrong codes and was turned away.", level="warn")
                    self._changed()
                    raise Refused(410, "Too many wrong codes. Enter the password again for a new one.")
                raise Refused(403, "That's not the code.")
            del self._pending[pid]
            did, secret = self._add(p["name"], "remote", p["ip"])
            token = self._open(did)
        self.core.log_app(f"{p['name']} ({p['ip']}) is now a trusted device.")
        self._changed()
        return {"device": did, "secret": secret, "token": token}

    # ---------------------------------------------------------------------------- the server PC
    def ticket(self):
        with self._lock:
            self._drop_old()
            t = secrets.token_urlsafe(24)
            self._tickets[t] = time.time() + TICKET_S
            return t

    def use_ticket(self, ticket, name, ip, did=None, secret=None):
        with self._lock:
            if time.time() > self._tickets.pop(str(ticket or ""), 0):
                raise Refused(401, "That link has already been used. Open OrbisFox from its shortcut again.")
            d = self._match(did, secret)
            if d and d["kind"] == "local":
                now = time.time()
                d.update(last_seen=now, expires=now + self._lasts(), ip=ip)
                self._save()
                return {"token": self._open(did)}
            did, secret = self._add(name or "This PC", "local", ip)
            out = {"device": did, "secret": secret, "token": self._open(did)}
        self._changed()
        return out

    def unlock_code(self):
        with self._lock:
            self._unlock = {"code": new_code(), "expires": time.time() + CODE_S}
            return self._unlock["code"]

    def unlock(self, token, code):
        with self._lock:
            s = self._sessions[token]
            u = self._unlock
            self.attempt("unlock")
            if not u or u["expires"] < time.time() or not _same_code(u["code"], code):
                raise Refused(403, "That's not the code, or it has run out.")
            self._unlock = None
            s["unlocked"] = time.time() + UNLOCK_S
            self.passed("unlock")
            name = self._devices[s["device"]]["name"]
        self.core.log_app(f"{name} may change protected settings for 15 minutes (code from the server PC).")

    # ---------------------------------------------------------------------------- every request
    def session(self, token):
        """The live session for a token, or None. Being used is what keeps a device "in use"."""
        with self._lock:
            s = self._sessions.get(str(token or ""))
            d = s and self._devices.get(s["device"])
            now = time.time()
            if not d or not self._usable(d, now):
                if s:
                    del self._sessions[token]
                return None
            d["last_seen"] = now
            if now - self._saved_at > SAVE_EVERY_S:
                try:
                    self._save()
                except OSError:
                    pass
            return {"token": token, "id": s["device"], "name": d["name"], "kind": d["kind"], "expires": d["expires"],
                    "stops": d["expires"] + HARD_STOP_S, "remind": now > d["expires"] - REMIND_S,
                    "local": d["kind"] == "local" or s["unlocked"] > now}

    def list(self, codes=False, current=None):
        with self._lock:
            self._drop_old()
            live = {s["device"] for s in self._sessions.values()}
            now = time.time()
            out = [{"id": k, "name": d["name"], "kind": d["kind"], "created": d["created"], "expires": d["expires"],
                    "last_seen": d["last_seen"], "ip": d["ip"], "expired": not self._usable(d, now),
                    "signed_in": k in live, "current": k == current} for k, d in self._devices.items()]
            waiting = [dict({"name": p["name"], "ip": p["ip"], "expires": p["expires"]}, **({"code": p["code"]} if codes else {}))
                       for p in self._pending.values()]
        return {"devices": sorted(out, key=lambda d: -d["last_seen"]), "waiting": waiting, "codes": codes}

    def revoke(self, did):
        with self._lock:
            d = self._devices.pop(str(did or ""), None)
            if not d:
                raise Refused(404, "That device is no longer on the list.")
            self._sessions = {t: s for t, s in self._sessions.items() if s["device"] != did}
            self._save()
        self.core.log_app(f"{d['name']} is no longer a trusted device.")
        self._changed()     # also wakes its open connection, which then closes
        return d["name"]
