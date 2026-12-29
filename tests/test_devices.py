"""Tests for signing in to the panel: trusted devices, codes, expiry and protected settings.

python -m unittest
"""
import http.client
import json
import os
import shutil
import stat
import tempfile
import time
import types
import unittest

from orbisfox import devices
from orbisfox.events import Hub
from orbisfox.httpd import PanelServer
from orbisfox.routes import PROTECTED, _protected_changes, router
from orbisfox.settings import Settings

DAY = 86400
PW = "correct horse"


class PanelAccess(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.logs = []
        self.start()
        self.panel.set_password(PW)

    def start(self):
        self.core = types.SimpleNamespace(
            data_dir=self.tmp, settings=Settings(os.path.join(self.tmp, "settings.json")), hub=Hub(),
            log_app=lambda m, level="info": self.logs.append(m), publish_server=lambda: None, snapshot=lambda: {"app": {}},
            worldmap=types.SimpleNamespace(serve_file=lambda p: (b"{}", "application/json") if p == "/players.json" else None))
        self.panel = PanelServer(self.core, router)
        self.port = self.panel.start(0, False)[1]
        self.addCleanup(self.panel.stop)

    def restart(self):
        self.core.devices._save()
        self.panel.stop()
        self.start()

    def call(self, path, body=None, token=None, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(c.close)
        h = dict(headers or {})
        if token:
            h["X-OrbisFox-Token"] = token
        h["Host"] = host or f"127.0.0.1:{self.port}"
        c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), h)
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")

    def local(self, **body):
        return self.call("/api/local", body, headers={"X-OrbisFox-Key": devices.read_key(self.tmp)})

    def trust(self, name="M2"):
        pid = self.call("/api/login", {"password": PW, "name": name})[1]["pair"]
        code = self.local(do="devices")[1]["waiting"][0]["code"]
        st, r = self.call("/api/pair", {"pair": pid, "code": code})
        self.assertEqual(st, 200)
        return r

    def test_loopback_alone_gets_nothing(self):
        for path in ("/api/token", "/api/settings", "/api/state", "/api/events?v=2", "/api/devices"):
            self.assertEqual(self.call(path)[0], 401, path)
        self.assertEqual(self.call("/api/command", {"command": "stop"})[0], 401)
        self.assertEqual(self.call("/api/local", {"do": "ticket"})[0], 401)
        self.assertEqual(self.call("/api/local", {"do": "ticket"}, headers={"X-OrbisFox-Key": "wrong"})[0], 401)
        self.assertEqual(self.call("/api/hello", host="evil.example")[0], 403)

    def test_the_map_needs_its_link(self):
        for path in ("/map", "/map/", "/map/players.json", "/map/x/players.json", "/map//players.json"):
            self.assertEqual(self.call(path)[0], 401, path)
        link = f"/map/{self.panel.map_key()}/players.json"
        self.assertEqual(self.call(link)[0], 200)
        self.restart()
        self.assertEqual(self.call(link)[0], 200)      # OBS keeps working
        self.assertEqual(self.call("/api/map/new-link", {}, token=self.trust()["token"])[0], 200)
        self.assertEqual(self.call(link)[0], 401)

    def test_password_alone_is_not_enough(self):
        self.assertEqual(self.call("/api/login", {"password": "nope"})[0], 401)
        st, r = self.call("/api/login", {"password": PW, "name": "M2"})
        self.assertEqual((st, sorted(r)), (200, ["pair"]))
        self.assertEqual(self.call("/api/pair", {"pair": r["pair"], "code": "x"})[0], 403)
        code = self.local(do="devices")[1]["waiting"][0]["code"]
        self.assertNotIn(code, " ".join(self.logs))
        for _ in range(4):
            last = self.call("/api/pair", {"pair": r["pair"], "code": "x"})[0]
        self.assertEqual(last, 410)
        self.assertEqual(self.call("/api/pair", {"pair": r["pair"], "code": code})[0], 410)

    def test_password_guesses_are_limited(self):
        got = [self.call("/api/login", {"password": "nope"})[0] for _ in range(9)]
        self.assertEqual(got, [401] * 8 + [429])
        self.assertEqual(self.call("/api/login", {"password": PW})[0], 429)

    def test_a_trusted_device_comes_back_after_a_restart(self):
        r = self.trust()
        self.assertEqual(self.call("/api/session", token=r["token"])[1]["name"], "M2")
        with open(os.path.join(self.tmp, "devices.json")) as f:
            self.assertNotIn(r["secret"], f.read())
        self.restart()
        self.assertEqual(self.call("/api/session", token=r["token"])[0], 401)
        st, again = self.call("/api/session", {"device": r["device"], "secret": r["secret"]})
        self.assertEqual(st, 200)
        self.assertEqual(self.call("/api/settings", token=again["token"])[0], 200)
        self.assertEqual(self.call("/api/session", {"device": r["device"], "secret": "x"})[0], 401)

    def age(self, did, expired_for, seen_ago):
        self.core.devices._devices[did].update(expires=time.time() - expired_for, last_seen=time.time() - seen_ago)

    def test_expiry_waits_until_the_device_is_idle(self):
        r = self.trust()
        dev = {"device": r["device"], "secret": r["secret"]}
        self.age(r["device"], 2 * DAY, 3600)             # ran out mid-stream
        self.assertEqual(self.call("/api/session", token=r["token"])[0], 200)
        self.age(r["device"], 2 * DAY, 3600)
        self.assertEqual(self.call("/api/session", dev)[0], 200)
        self.age(r["device"], 2 * DAY, 1.1 * DAY)        # nobody used it for a day
        self.assertEqual(self.call("/api/session", dev)[0], 401)
        self.assertEqual(self.call("/api/session", token=r["token"])[0], 401)
        self.age(r["device"], 7.1 * DAY, 60)             # the hard stop
        self.assertEqual(self.call("/api/session", dev)[0], 401)
        st, back = self.call("/api/login", dict(dev, password=PW))   # renewing needs no code
        self.assertEqual((st, sorted(back)), (200, ["token"]))
        self.assertGreater(self.core.devices._devices[r["device"]]["expires"], time.time() + 29 * DAY)

    def test_revoking_ends_an_open_connection_at_once(self):
        r, other = self.trust(), self.trust("Fox-1")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(c.close)
        c.request("GET", f"/api/events?v=2&token={r['token']}")
        stream = c.getresponse()
        self.assertEqual(stream.readline(), b"event: snapshot\n")
        self.assertEqual(self.call("/api/devices/revoke", {"id": r["device"]}, token=other["token"])[0], 200)
        stream.read()       # returns only because the server closed it
        self.assertEqual(self.call("/api/session", {"device": r["device"], "secret": r["secret"]})[0], 401)

    def test_protected_settings_need_the_server_pc(self):
        r = self.trust()
        change = {"changes": {"java": "/tmp/evil"}}
        st, err = self.call("/api/settings", change, token=r["token"])
        self.assertEqual((st, err.get("needs")), (403, "unlock"))
        self.assertEqual(self.core.settings["java"], "")
        self.assertEqual(self.call("/api/fs/list", token=r["token"])[0], 403)
        self.assertEqual(self.call("/api/settings", {"changes": {"java": "", "ram_max_gb": 8}}, token=r["token"])[0], 200)
        code = self.local(do="unlock")[1]["code"]
        self.assertEqual(self.call("/api/unlock", {"code": "0"}, token=r["token"])[0], 403)
        self.assertEqual(self.call("/api/unlock", {"code": code}, token=r["token"])[0], 200)
        self.assertEqual(self.call("/api/unlock", {"code": code}, token=r["token"])[0], 403)
        self.assertEqual(self.call("/api/settings", change, token=r["token"])[0], 200)
        self.assertEqual(self.core.settings["java"], "/tmp/evil")

    def test_every_protected_setting_is_noticed(self):
        s = Settings(os.path.join(self.tmp, "other.json"))
        for path, label in PROTECTED.items():
            top, _, key = path.partition(".")
            self.assertEqual(_protected_changes(s, {top: {key: "9"} if key else "9"}), [label])
        with self.assertRaises(ValueError):
            _protected_changes(s, {"updates": "x"})

    def test_ticket_opens_the_window_once(self):
        t = self.local(do="ticket")[1]["ticket"]
        st, r = self.call("/api/session", {"ticket": t})
        self.assertEqual(st, 200)
        self.assertTrue(self.call("/api/session", token=r["token"])[1]["local"])
        self.assertEqual(self.call("/api/session", {"ticket": t})[0], 401)
        t = self.local(do="ticket")[1]["ticket"]         # the same window again isn't a second device
        self.call("/api/session", {"ticket": t, "device": r["device"], "secret": r["secret"]})
        self.assertEqual(len(self.core.devices._devices), 1)

    def test_changing_the_password_takes_the_current_one(self):
        r = self.trust()
        self.assertEqual(self.call("/api/settings/password", {"password": "new password"}, token=r["token"])[0], 401)
        self.assertEqual(self.call("/api/settings/password", {"password": "new password", "current": PW}, token=r["token"])[0], 200)
        self.assertEqual(self.local(do="password", password="another one")[0], 200)
        self.assertEqual(self.call("/api/login", {"password": "another one"})[0], 200)

    def test_a_refused_post_does_not_garble_the_next_request(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(c.close)
        c.request("POST", "/api/command", json.dumps({"command": "who"}))
        r = c.getresponse()
        r.read()
        self.assertEqual((r.status, r.getheader("Connection")), (401, "close"))
        c.request("GET", "/api/hello")
        self.assertEqual(c.getresponse().status, 200)

    @unittest.skipIf(os.name == "nt", "file modes")
    def test_key_file_is_private(self):
        mode = stat.S_IMODE(os.stat(os.path.join(self.tmp, devices.KEY_FILE)).st_mode)
        self.assertEqual(mode, 0o600)

    def test_codes_are_only_listed_for_the_server_pc(self):
        r = self.trust()
        self.call("/api/login", {"password": PW, "name": "Another"})
        self.assertNotIn("code", self.call("/api/devices", token=r["token"])[1]["waiting"][0])


if __name__ == "__main__":
    unittest.main()
