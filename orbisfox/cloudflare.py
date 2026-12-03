"""Cloudflare: a tunnel to the map plus an Access login in front of it, managed from OrbisFox.

OrbisFox creates (or reuses) everything it needs in your Cloudflare account with one API token:

    Tunnel "OrbisFox"           cloudflared on this PC connects out to Cloudflare; no ports to open
    DNS CNAME <hostname>        points your address at the tunnel
    Access policy               "OrbisFox friends": allow these email addresses
    Access application          "OrbisFox map" on <hostname>, using that policy
    One-time PIN login          friends sign in with a code sent to their email (Google and others
                                work too if you add them in Cloudflare)

The friends list lives in OrbisFox's settings and is written to the policy whenever it changes.
API reference: https://developers.cloudflare.com/api/
"""
import base64
import json
import os
import re
from urllib.parse import urlencode

from . import net

API = "https://api.cloudflare.com/client/v4"
TUNNEL_NAME = "OrbisFox"
POLICY_NAME = "OrbisFox friends"
APP_NAME = "OrbisFox map"
EMAIL_RE = re.compile(r"^[^@\s,;]{1,64}@[A-Za-z0-9.\-]{1,253}\.[A-Za-z]{2,63}$")
HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

# What the API token needs (the names Cloudflare's token builder uses).
TOKEN_PERMISSIONS = [
    ("Account", "Cloudflare Tunnel", "Edit"),
    ("Account", "Access: Apps and Policies", "Edit"),
    ("Account", "Access: Organizations, Identity Providers, and Groups", "Edit"),
    ("Zone", "Zone", "Read"),
    ("Zone", "DNS", "Edit"),
]


class CloudflareError(RuntimeError):
    def __init__(self, message, status=None, codes=()):
        super().__init__(message)
        self.status = status
        self.codes = set(codes)


def clean_email(email):
    e = str(email or "").strip().lower()
    if not EMAIL_RE.match(e):
        raise ValueError(f"\"{email}\" doesn't look like an email address.")
    return e


def clean_host(host):
    h = str(host or "").strip().lower()
    h = re.sub(r"^https?://", "", h).split("/")[0].rstrip(".")
    if not HOST_RE.match(h):
        raise ValueError("Enter an address like hytale.example.com.")
    return h


class Client:
    def __init__(self, token, http=None):
        self.token = (token or "").strip()
        if not self.token:
            raise ValueError("Paste a Cloudflare API token first.")
        self._http = http or net.request

    def call(self, method, path, body=None, params=None):
        url = API + path + ("?" + urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        status, raw = self._http(method, url, {"Authorization": f"Bearer {self.token}",
                                               "Content-Type": "application/json"}, data, 30)
        try:
            j = json.loads(raw or b"{}")
        except ValueError:
            raise CloudflareError(f"Cloudflare answered with something unexpected (HTTP {status}).", status)
        if not j.get("success"):
            errs = j.get("errors") or []
            msg = "; ".join(f"{e.get('message')} (code {e.get('code')})" for e in errs if isinstance(e, dict))
            codes = {e.get("code") for e in errs if isinstance(e, dict)}
            if codes & {6003, 6111, 9106}:
                msg = "Cloudflare doesn't recognize that API token. Copy it again (Cloudflare shows it only once)."
            elif status in (401, 403) or codes & {9109, 10000, 10001}:
                msg = ("Cloudflare refused the API token for this step. Check that it has these permissions: " +
                       ", ".join(f"{a} / {b} / {c}" for a, b, c in TOKEN_PERMISSIONS) + (f". ({msg})" if msg else "."))
            raise CloudflareError(msg or f"Cloudflare answered HTTP {status}.", status,
                                  [e.get("code") for e in errs if isinstance(e, dict)])
        return j.get("result")


def find_zone(cf, host):
    """(zone_id, account_id, zone_name) for the zone that holds `host`."""
    labels = host.split(".")
    for i in range(len(labels) - 1):
        name = ".".join(labels[i:])
        res = cf.call("GET", "/zones", params={"name": name}) or []
        if res:
            z = res[0]
            return z["id"], (z.get("account") or {}).get("id"), z["name"]
    raise CloudflareError(f"None of your Cloudflare sites holds {host}. Use an address under a domain "
                          "you manage in this Cloudflare account, and check the token's zone permissions.")


def team_domain(cf, account):
    try:
        org = cf.call("GET", f"/accounts/{account}/access/organizations") or {}
    except CloudflareError:
        org = {}
    dom = org.get("auth_domain") if isinstance(org, dict) else None
    if not dom:
        raise CloudflareError("Cloudflare Zero Trust isn't turned on for this account yet. In the Cloudflare "
                              "dashboard open Zero Trust, pick a team name and the Free plan, then try again.")
    return dom


def ensure_pin_login(cf, account):
    idps = cf.call("GET", f"/accounts/{account}/access/identity_providers") or []
    if not any(i.get("type") == "onetimepin" for i in idps):
        cf.call("POST", f"/accounts/{account}/access/identity_providers",
                {"name": "One-time PIN", "type": "onetimepin", "config": {}})
    return [i.get("type") for i in idps] or ["onetimepin"]


def ensure_tunnel(cf, account, tunnel_id=None):
    if tunnel_id:
        try:
            t = cf.call("GET", f"/accounts/{account}/cfd_tunnel/{tunnel_id}")
            if t and not t.get("deleted_at"):
                return t["id"]
        except CloudflareError:
            pass
    found = cf.call("GET", f"/accounts/{account}/cfd_tunnel", params={"name": TUNNEL_NAME, "is_deleted": "false"}) or []
    if found:
        return found[0]["id"]
    t = cf.call("POST", f"/accounts/{account}/cfd_tunnel",
                {"name": TUNNEL_NAME, "config_src": "cloudflare",
                 "tunnel_secret": base64.b64encode(os.urandom(32)).decode()})
    return t["id"]


def tunnel_token(cf, account, tunnel_id):
    tok = cf.call("GET", f"/accounts/{account}/cfd_tunnel/{tunnel_id}/token")
    if not isinstance(tok, str) or len(tok) < 20:
        raise CloudflareError("Cloudflare didn't return a tunnel token.")
    return tok


def route_tunnel(cf, account, tunnel_id, host, local_port):
    cf.call("PUT", f"/accounts/{account}/cfd_tunnel/{tunnel_id}/configurations",
            {"config": {"ingress": [{"hostname": host, "service": f"http://127.0.0.1:{int(local_port)}"},
                                    {"service": "http_status:404"}]}})


def ensure_dns(cf, zone, host, tunnel_id):
    target = f"{tunnel_id}.cfargotunnel.com"
    recs = cf.call("GET", f"/zones/{zone}/dns_records", params={"name.exact": host}) or []
    recs = [r for r in recs if (r.get("name") or "").lower() == host]
    for r in recs:
        if r.get("type") == "CNAME" and (r.get("content") or "").lower() == target:
            if not r.get("proxied"):
                cf.call("PATCH", f"/zones/{zone}/dns_records/{r['id']}", {"proxied": True})
            return r["id"]
    if recs:
        r = recs[0]
        raise CloudflareError(f"{host} already has a DNS record ({r.get('type')} → {r.get('content')}). OrbisFox "
                              "won't replace it: delete it in Cloudflare, or choose another address.")
    r = cf.call("POST", f"/zones/{zone}/dns_records",
                {"type": "CNAME", "name": host, "content": target, "proxied": True, "ttl": 1,
                 "comment": "OrbisFox map (Cloudflare Tunnel)"})
    return r["id"]


def policy_body(emails):
    return {"name": POLICY_NAME, "decision": "allow",
            "include": [{"email": {"email": e}} for e in emails]}


def ensure_policy(cf, account, emails, policy_id=None):
    if not emails:
        raise ValueError("Add at least your own email address.")
    body = policy_body(emails)
    if policy_id:
        try:
            cf.call("PUT", f"/accounts/{account}/access/policies/{policy_id}", body)
            return policy_id
        except CloudflareError as e:
            if e.status != 404:
                raise
    for p in cf.call("GET", f"/accounts/{account}/access/policies") or []:
        if p.get("name") == POLICY_NAME:
            cf.call("PUT", f"/accounts/{account}/access/policies/{p['id']}", body)
            return p["id"]
    return cf.call("POST", f"/accounts/{account}/access/policies", body)["id"]


def ensure_app(cf, account, host, policy_id, session_hours=720):
    """(app_id, aud) of the Access application protecting `host`."""
    body = {"name": APP_NAME, "domain": host, "type": "self_hosted", "app_launcher_visible": False,
            "session_duration": f"{max(1, min(720, int(session_hours)))}h",
            "policies": [{"id": policy_id, "precedence": 1}]}
    app = None
    for a in cf.call("GET", f"/accounts/{account}/access/apps") or []:
        dom = (a.get("domain") or "").lower().rstrip("/")
        if dom == host or dom.startswith(host + "/"):
            app = cf.call("PUT", f"/accounts/{account}/access/apps/{a['id']}", body)
            break
    if app is None:
        app = cf.call("POST", f"/accounts/{account}/access/apps", body)
    aud = app.get("aud")
    if not aud:
        aud = (cf.call("GET", f"/accounts/{account}/access/apps/{app['id']}") or {}).get("aud")
    if not aud:
        raise CloudflareError("Cloudflare didn't return the application's audience tag.")
    return app["id"], aud


def revoke(cf, account, email):
    """Signs someone out of Access everywhere (their next visit asks them to log in again)."""
    cf.call("POST", f"/accounts/{account}/access/organizations/revoke_user", {"email": email})


def setup(token, host, emails, local_port, known=None, session_hours=720, http=None, log=lambda m: None):
    """Creates or updates everything. Returns what OrbisFox keeps (ids, tunnel token, team domain, aud)."""
    known = dict(known or {})
    cf = Client(token, http)
    host = clean_host(host)
    log("Finding your domain in Cloudflare...")
    zone, account, zone_name = find_zone(cf, host)
    if not account:
        raise CloudflareError("Cloudflare didn't say which account owns that domain.")
    log("Checking Cloudflare Zero Trust...")
    team = team_domain(cf, account)
    ensure_pin_login(cf, account)
    log("Setting up the tunnel...")
    tid = ensure_tunnel(cf, account, known.get("tunnel") if known.get("account") == account else None)
    route_tunnel(cf, account, tid, host, local_port)
    ttoken = tunnel_token(cf, account, tid)
    # The login goes up before the address points anywhere, so there is never a moment without it.
    log("Setting up the login...")
    pid = ensure_policy(cf, account, emails, known.get("policy") if known.get("account") == account else None)
    app, aud = ensure_app(cf, account, host, pid, session_hours)
    log(f"Pointing {host} at the tunnel...")
    rid = ensure_dns(cf, zone, host, tid)
    return {"account": account, "zone": zone, "zone_name": zone_name, "tunnel": tid, "dns_record": rid,
            "policy": pid, "app": app, "aud": aud, "team_domain": team, "tunnel_token": ttoken, "host": host}


def teardown(token, ids, http=None):
    """Removes OrbisFox's application, policy, DNS record and tunnel. Returns problems (best effort)."""
    cf = Client(token, http)
    acc, problems = ids.get("account"), []
    steps = [("DELETE", f"/accounts/{acc}/access/apps/{ids.get('app')}", ids.get("app")),
             ("DELETE", f"/accounts/{acc}/access/policies/{ids.get('policy')}", ids.get("policy")),
             ("DELETE", f"/zones/{ids.get('zone')}/dns_records/{ids.get('dns_record')}", ids.get("dns_record")),
             ("DELETE", f"/accounts/{acc}/cfd_tunnel/{ids.get('tunnel')}", ids.get("tunnel"))]
    for method, path, needed in steps:
        if not needed:
            continue
        try:
            cf.call(method, path)
        except CloudflareError as e:
            if e.status != 404:
                problems.append(str(e))
    return problems
