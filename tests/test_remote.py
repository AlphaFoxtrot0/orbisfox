"""Remote viewing: Cloudflare setup (against a fake API), Access login tokens, and the tunnel listener.

python -m unittest
"""
import base64
import hashlib
import json
import os
import random
import shutil
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request

from orbisfox import accessjwt, cloudflare, net, remote as remote_mod
from orbisfox.settings import Settings

TEAM = "orbisfriends.cloudflareaccess.com"
AUD = "a" * 64


# ------------------------------------------------------------------------------ a small RSA signer
def _is_prime(n):
    if n < 4:
        return n in (2, 3)
    if n % 2 == 0:
        return False
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(24):
        x = pow(random.randrange(2, n - 1), d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits):
    while True:
        p = random.getrandbits(bits) | (1 << (bits - 1)) | 1
        if _is_prime(p):
            return p


def make_key():
    e = 65537
    while True:
        p, q = _prime(512), _prime(512)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e:
            return p * q, e, pow(e, -1, phi)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign_token(key, claims, kid="k1"):
    n, e, d = key
    head = b64(json.dumps({"alg": "RS256", "kid": kid, "typ": "JWT"}).encode())
    body = b64(json.dumps(claims).encode())
    size = (n.bit_length() + 7) // 8
    digest = accessjwt.SHA256_PREFIX + hashlib.sha256(f"{head}.{body}".encode()).digest()
    em = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    sig = pow(int.from_bytes(em, "big"), d, n).to_bytes(size, "big")
    return f"{head}.{body}.{b64(sig)}"


KEY = make_key()


def claims(email="me@example.com", **over):
    c = {"aud": [AUD], "iss": f"https://{TEAM}", "email": email, "exp": time.time() + 3600, "iat": time.time()}
    c.update(over)
    return c


def certs(url):
    n, e, _ = KEY
    return json.dumps({"keys": [{"kid": "k1", "kty": "RSA", "alg": "RS256",
                                 "n": b64(n.to_bytes((n.bit_length() + 7) // 8, "big")),
                                 "e": b64(e.to_bytes(3, "big"))}]}).encode()


class AccessTokens(unittest.TestCase):
    def setUp(self):
        accessjwt._keys.clear()

    def test_valid_token(self):
        c = accessjwt.verify(sign_token(KEY, claims()), TEAM, AUD, fetch=certs)
        self.assertEqual(c["email"], "me@example.com")

    def test_rejections(self):
        bad = [
            sign_token(KEY, claims(aud=["someone-else"])),
            sign_token(KEY, claims(iss="https://evil.cloudflareaccess.com")),
            sign_token(KEY, claims(exp=time.time() - 3600)),
            sign_token(KEY, claims(nbf=time.time() + 3600)),
            sign_token(KEY, claims(), kid="unknown"),
            sign_token(make_key(), claims()),                       # signed by another key
            "not.a.token", "", None,
        ]
        tampered = sign_token(KEY, claims()).split(".")
        tampered[1] = b64(json.dumps(claims(email="intruder@example.com")).encode())
        bad.append(".".join(tampered))
        for tok in bad:
            with self.assertRaises(accessjwt.Denied, msg=str(tok)[:40]):
                accessjwt.verify(tok, TEAM, AUD, fetch=certs)


# ------------------------------------------------------------------------------ a fake Cloudflare API
class FakeCloudflare:
    def __init__(self, zero_trust=True):
        self.calls = []
        self.zero_trust = zero_trust
        self.tunnels, self.dns, self.policies, self.apps, self.idps = {}, {}, {}, {}, []
        self.config = None
        self.n = 0

    def _id(self):
        self.n += 1
        return f"id{self.n:04d}"

    def __call__(self, method, url, headers, body, timeout):
        assert headers["Authorization"] == "Bearer tok"
        path, _, query = url[len(cloudflare.API):].partition("?")
        data = json.loads(body) if body else None
        self.calls.append((method, path, data))
        ok = lambda result: (200, json.dumps({"success": True, "errors": [], "result": result}).encode())  # noqa: E731
        parts = path.strip("/").split("/")
        if path == "/zones":
            return ok([{"id": "zone1", "name": "example.com", "account": {"id": "acc1"}}] if "name=example.com" in query else [])
        if path == "/accounts/acc1/access/organizations":
            return ok({"auth_domain": TEAM}) if self.zero_trust else (404, b'{"success":false,"errors":[{"code":7003,"message":"not found"}]}')
        if path == "/accounts/acc1/access/identity_providers":
            if method == "POST":
                self.idps.append(data)
            return ok(self.idps if method == "GET" else data)
        if parts[:3] == ["accounts", "acc1", "cfd_tunnel"]:
            if len(parts) == 3 and method == "GET":
                return ok([t for t in self.tunnels.values() if t["name"] == "OrbisFox"])
            if len(parts) == 3 and method == "POST":
                t = {"id": self._id(), "name": data["name"]}
                self.tunnels[t["id"]] = t
                return ok(t)
            if parts[-1] == "token":
                return ok("eyJ" + "x" * 60)
            if parts[-1] == "configurations":
                self.config = data
                return ok({})
            return ok(self.tunnels.get(parts[3]))
        if parts[:3] == ["zones", "zone1", "dns_records"]:
            if method == "GET":
                return ok([r for r in self.dns.values() if r["name"] == "hytale.example.com"])
            if method == "POST":
                r = dict(data, id=self._id())
                self.dns[r["id"]] = r
                return ok(r)
            return ok({})
        if parts[:4] == ["accounts", "acc1", "access", "policies"]:
            if method == "GET":
                return ok(list(self.policies.values()))
            pid = parts[4] if len(parts) > 4 else self._id()
            self.policies[pid] = dict(data, id=pid)
            return ok(self.policies[pid])
        if parts[:4] == ["accounts", "acc1", "access", "apps"]:
            if method == "GET" and len(parts) == 4:
                return ok(list(self.apps.values()))
            aid = parts[4] if len(parts) > 4 else self._id()
            if method in ("POST", "PUT"):
                self.apps[aid] = dict(data, id=aid, aud=AUD)
            return ok(self.apps.get(aid))
        if path.endswith("revoke_user"):
            return ok(True)
        return 404, b'{"success":false,"errors":[{"code":0,"message":"no route"}]}'


class CloudflareSetup(unittest.TestCase):
    def test_setup_creates_everything_once(self):
        fake = FakeCloudflare()
        out = cloudflare.setup("tok", "https://Hytale.Example.com/map", ["me@example.com", "pal@example.com"], 8768, http=fake)
        self.assertEqual((out["host"], out["team_domain"], out["aud"]), ("hytale.example.com", TEAM, AUD))
        self.assertEqual(fake.config["config"]["ingress"][0], {"hostname": "hytale.example.com", "service": "http://127.0.0.1:8768"})
        self.assertEqual(fake.config["config"]["ingress"][-1], {"service": "http_status:404"})
        rec = next(iter(fake.dns.values()))
        self.assertEqual((rec["type"], rec["content"], rec["proxied"]), ("CNAME", f"{out['tunnel']}.cfargotunnel.com", True))
        pol = fake.policies[out["policy"]]
        self.assertEqual(pol["include"], [{"email": {"email": "me@example.com"}}, {"email": {"email": "pal@example.com"}}])
        app = fake.apps[out["app"]]
        self.assertEqual((app["domain"], app["type"], app["policies"]), ("hytale.example.com", "self_hosted", [{"id": out["policy"], "precedence": 1}]))
        self.assertEqual([i["type"] for i in fake.idps], ["onetimepin"])
        # The login exists before the address points at the tunnel.
        order = [c[1] for c in fake.calls if c[0] == "POST"]
        self.assertLess(order.index("/accounts/acc1/access/apps"), order.index("/zones/zone1/dns_records"))
        # Running it again reuses everything.
        again = cloudflare.setup("tok", "hytale.example.com", ["me@example.com"], 8768, known=out, http=fake)
        self.assertEqual((len(fake.tunnels), len(fake.dns), len(fake.policies), len(fake.apps), len(fake.idps)), (1, 1, 1, 1, 1))
        self.assertEqual(again["tunnel"], out["tunnel"])
        self.assertEqual(fake.policies[out["policy"]]["include"], [{"email": {"email": "me@example.com"}}])

    def test_refuses_to_replace_someone_elses_dns_record(self):
        fake = FakeCloudflare()
        fake.dns["x"] = {"id": "x", "name": "hytale.example.com", "type": "A", "content": "203.0.113.9"}
        with self.assertRaises(cloudflare.CloudflareError) as e:
            cloudflare.setup("tok", "hytale.example.com", ["me@example.com"], 8768, http=fake)
        self.assertIn("already has a DNS record", str(e.exception))
        self.assertEqual(fake.dns["x"]["content"], "203.0.113.9")

    def test_needs_zero_trust_and_a_known_domain(self):
        with self.assertRaises(cloudflare.CloudflareError) as e:
            cloudflare.setup("tok", "hytale.example.com", ["me@example.com"], 8768, http=FakeCloudflare(zero_trust=False))
        self.assertIn("Zero Trust", str(e.exception))
        with self.assertRaises(cloudflare.CloudflareError):
            cloudflare.setup("tok", "map.other.net", ["me@example.com"], 8768, http=FakeCloudflare())

    def test_input_checks(self):
        self.assertEqual(cloudflare.clean_email(" Pal@Example.com "), "pal@example.com")
        for bad in ("pal", "a@b", "a b@c.com", "x@y.com,z@w.com"):
            with self.assertRaises(ValueError):
                cloudflare.clean_email(bad)
        with self.assertRaises(ValueError):
            cloudflare.clean_host("not a host")


# ------------------------------------------------------------------------------ the tunnel listener
class TunnelListener(unittest.TestCase):
    def setUp(self):
        from orbisfox.remote import Remote
        accessjwt._keys.clear()
        n, e, _ = KEY
        accessjwt._keys[TEAM] = {"t": time.time(), "keys": {"k1": (n, e)}}
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        mapdir = os.path.join(self.tmp, "map")
        os.makedirs(mapdir)
        with open(os.path.join(mapdir, "index.html"), "w") as f:
            f.write("<h1>map</h1>")
        s = Settings(os.path.join(self.tmp, "s.json"))
        port = random.randint(20000, 40000)
        s.update({"remote": {"enabled": True, "host": "hytale.example.com", "owner": "me@example.com",
                             "friends": [{"email": "pal@example.com"}], "local_port": port, "team_domain": TEAM,
                             "aud": AUD, "tunnel_token": "x", "ids": {}}})
        from orbisfox.worldmap import WorldMap
        core = types.SimpleNamespace(settings=s, data_dir=self.tmp, log_app=lambda *a, **k: None,
                                     hub=types.SimpleNamespace(publish=lambda *a: None))
        core.settings.update({"map": {"dir": mapdir}})
        core.worldmap = WorldMap(core)
        self.remote = Remote(core)
        self.remote._start_listener()
        self.addCleanup(self.remote.httpd.server_close)
        self.addCleanup(self.remote.httpd.shutdown)
        self.base = f"http://127.0.0.1:{port}"

    def get(self, path, token=None, cookie=None):
        req = urllib.request.Request(self.base + path)
        if token:
            req.add_header("Cf-Access-Jwt-Assertion", token)
        if cookie:
            req.add_header("Cookie", f"CF_Authorization={cookie}")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_only_friends_with_a_valid_login(self):
        self.assertEqual(self.get("/map/index.html")[0], 403)
        self.assertEqual(self.get("/map/index.html", "garbage")[0], 403)
        st, body = self.get("/map/index.html", sign_token(KEY, claims("pal@example.com")))
        self.assertEqual((st, body), (200, b"<h1>map</h1>"))
        self.assertEqual(self.get("/map/index.html", cookie=sign_token(KEY, claims("ME@example.com".lower())))[0], 200)
        st, body = self.get("/map/index.html", sign_token(KEY, claims("stranger@example.com")))
        self.assertEqual(st, 403)
        self.assertIn(b"friends list", body)
        self.assertEqual(self.get("/map/../s.json", sign_token(KEY, claims()))[0], 404)
        self.assertIn("pal@example.com", self.remote.viewers)

    def test_removing_a_friend_locks_them_out_at_once(self):
        tok = sign_token(KEY, claims("pal@example.com"))
        self.assertEqual(self.get("/map/index.html", tok)[0], 200)
        self.remote.core.settings.update({"remote": {"friends": []}})
        self.assertEqual(self.get("/map/index.html", tok)[0], 403)

    def test_root_goes_to_the_map(self):
        req = urllib.request.Request(self.base + "/")

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                return None
        try:
            urllib.request.build_opener(NoRedirect).open(req, timeout=5)
        except urllib.error.HTTPError as e:
            self.assertEqual((e.code, e.headers["Location"]), (302, "/map/"))


# ------------------------------------------------------------------------------ VPNs and other tunnels
class HomeNetworkAddress(unittest.TestCase):
    def test_vpn_and_virtual_adapters_are_left_out(self):
        adapters = [
            {"ip": "10.8.0.5", "name": "NordLynx", "desc": "NordLynx Tunnel", "gw": True},
            {"ip": "10.2.0.2", "name": "Ethernet 3", "desc": "TAP-Windows Adapter V9", "gw": True},
            {"ip": "172.27.16.1", "name": "vEthernet (WSL)", "desc": "Hyper-V Virtual Ethernet Adapter", "gw": False},
            {"ip": "192.168.1.40", "name": "Ethernet", "desc": "Realtek PCIe GbE", "gw": True},
            {"ip": "169.254.3.3", "name": "Wi-Fi", "desc": "Intel Wi-Fi 6", "gw": False},
            {"ip": "8.8.8.8", "name": "Odd", "desc": "Public address", "gw": True},
        ]
        # With the VPN on, the "route" answer is the VPN's address; the physical one wins anyway.
        self.assertEqual(net.pick_lan(adapters, guess="10.8.0.5"), ["192.168.1.40"])

    def test_order_and_fallback(self):
        two = [{"ip": "192.168.1.40", "name": "Ethernet", "desc": "", "gw": False},
               {"ip": "192.168.1.41", "name": "Wi-Fi", "desc": "", "gw": True},
               {"ip": "192.168.1.42", "name": "Ethernet 2", "desc": "", "gw": True}]
        self.assertEqual(net.pick_lan(two), ["192.168.1.41", "192.168.1.42", "192.168.1.40"])
        self.assertEqual(net.pick_lan(two, guess="192.168.1.42")[0], "192.168.1.42")
        self.assertEqual(net.pick_lan([], guess="192.168.0.9"), ["192.168.0.9"])
        self.assertEqual(net.pick_lan([], guess="127.0.0.1"), [])


class TunnelBehindVpn(unittest.TestCase):
    def setUp(self):
        from orbisfox.remote import Remote
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        s = Settings(os.path.join(self.tmp, "s.json"))
        s.update({"remote": {"enabled": True, "host": "hytale.example.com", "owner": "me@example.com", "local_port": 8768,
                             "team_domain": TEAM, "aud": AUD, "tunnel_token": "x", "api_token": "tok",
                             "ids": {"account": "acc1", "tunnel": "t1", "policy": "p1"}}})
        self.logs = []
        core = types.SimpleNamespace(settings=s, data_dir=self.tmp, log_app=lambda m, **k: self.logs.append(m),
                                     hub=types.SimpleNamespace(publish=lambda *a: None))
        self.remote = Remote(core)
        self.fake = FakeCloudflare()
        real_req, real_lan = cloudflare.net.request, net.lan_addresses
        cloudflare.net.request = self.fake
        net.lan_addresses = lambda max_age=300: ["192.168.1.40"]
        self.addCleanup(setattr, cloudflare.net, "request", real_req)
        self.addCleanup(setattr, net, "lan_addresses", real_lan)

    def test_normally_127_0_0_1_and_no_cloudflare_calls(self):
        self.assertEqual(self.remote.origin_host(), "127.0.0.1")
        self.remote._ensure_route()
        self.assertEqual(self.fake.calls, [])

    def test_switches_to_the_home_address_when_cloudflared_cant_reach_it(self):
        line = ('2026-12-06T10:00:00Z ERR  error="Unable to reach the origin service. The service may be down or it '
                'may not be responding to traffic from cloudflared: dial tcp 127.0.0.1:8768: connectex: An attempt was '
                'made to access a socket in a way forbidden by its access permissions."')
        self.remote._origin_unreachable(line)
        self.assertTrue(self.remote.cfg["origin_fallback"])
        self.assertEqual(self.remote.origin_host(), "192.168.1.40")
        self.remote._ensure_route()
        self.assertEqual(self.fake.config["config"]["ingress"][0],
                         {"hostname": "hytale.example.com", "service": "http://192.168.1.40:8768"})
        self.assertEqual(self.remote.cfg["routed_to"], "192.168.1.40:8768")
        n = len(self.fake.calls)
        self.remote._ensure_route()           # nothing changed: Cloudflare isn't asked again
        self.assertEqual(len(self.fake.calls), n)
        # Choosing "This PC only" by hand moves it back.
        self.remote.set_options(origin="local")
        self.remote._ensure_route()
        self.assertEqual(self.fake.config["config"]["ingress"][0]["service"], "http://127.0.0.1:8768")

    def test_manual_choice_is_left_alone(self):
        self.remote.set_options(origin="local")
        self.remote._origin_unreachable("Unable to reach the origin service ... 127.0.0.1:8768")
        self.assertFalse(self.remote.cfg["origin_fallback"])
        self.assertEqual(self.remote.origin_host(), "127.0.0.1")

    def test_http2_by_default(self):
        self.assertEqual(self.remote.cfg["protocol"], "http2")
        with self.assertRaises(ValueError):
            self.remote.set_options(protocol="carrier-pigeon")
        self.assertEqual(self.remote.set_options(protocol="quic")["protocol"], "quic")

    def test_removing_a_friend_doesnt_sign_them_out_elsewhere(self):
        self.remote.add_friend("pal@example.com")
        self.remote.remove_friend("pal@example.com")
        self.assertFalse([c for c in self.fake.calls if "revoke" in c[1]])
        self.assertEqual(self.fake.policies["p1"]["include"], [{"email": {"email": "me@example.com"}}])

    def test_leftover_cloudflared_must_be_the_same_process(self):
        killed = []
        real_run, real_started = remote_mod.subprocess.run, remote_mod.process_started
        remote_mod.subprocess.run = lambda args, **k: killed.append(args)
        self.addCleanup(setattr, remote_mod.subprocess, "run", real_run)
        self.addCleanup(setattr, remote_mod, "process_started", real_started)
        pidfile = os.path.join(self.tmp, "cloudflared.pid")

        def leftover(content, now_started):
            with open(pidfile, "w") as f:
                f.write(content)
            remote_mod.process_started = lambda pid: now_started
            killed.clear()
            self.remote._kill_leftover()
            self.assertFalse(os.path.exists(pidfile))
            return list(killed)
        # After a reboot PID 4321 is someone else's cloudflared (EchoFox's tunnel): started at another time.
        self.assertEqual(leftover(json.dumps({"pid": 4321, "started": 111}), 222), [])
        # The old plain-number file can't be checked, so it is left alone.
        self.assertEqual(leftover("4321", 111), [])
        # Not running any more.
        self.assertEqual(leftover(json.dumps({"pid": 4321, "started": 111}), None), [])
        # Really the one OrbisFox started.
        got = leftover(json.dumps({"pid": 4321, "started": 111}), 111)
        if os.name == "nt":
            self.assertEqual(len(got), 1)
            self.assertIn("4321", got[0])

    def test_process_start_time(self):
        self.assertIsNotNone(remote_mod.process_started(os.getpid()))
        self.assertIsNone(remote_mod.process_started(2 ** 22 + 7))


if __name__ == "__main__":
    unittest.main()
