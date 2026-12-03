"""Checks the Cloudflare Access login token on every request that comes through the tunnel.

Cloudflare Access already stops anyone not on the friends list, but OrbisFox checks again: if the
Access application were ever removed or misconfigured, the map would otherwise be open to anyone
who found the address. The token (header Cf-Access-Jwt-Assertion, or cookie CF_Authorization) is a
JWT signed with RS256 by your team's keys at https://<team>.cloudflareaccess.com/cdn-cgi/access/certs.
See https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/

Plain Python: RSA PKCS#1 v1.5 verification is a modular exponentiation and a byte comparison.
"""
import base64
import hashlib
import hmac
import json
import threading
import time

from . import net

# DER prefix of a SHA-256 DigestInfo (RFC 8017, section 9.2).
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
_keys = {}         # team domain -> {"t": fetched at, "keys": {kid: (n, e)}}
_lock = threading.Lock()


class Denied(Exception):
    pass


def _b64(s):
    if isinstance(s, str):
        s = s.encode()
    return base64.urlsafe_b64decode(s + b"=" * (-len(s) % 4))


def _int(s):
    return int.from_bytes(_b64(s), "big")


def _fetch_keys(team, fetch):
    raw = fetch(f"https://{team}/cdn-cgi/access/certs")
    data = json.loads(raw)
    keys = {}
    for k in data.get("keys") or []:
        if k.get("kty") == "RSA" and k.get("kid") and k.get("n") and k.get("e"):
            keys[k["kid"]] = (_int(k["n"]), _int(k["e"]))
    if not keys:
        raise Denied("Cloudflare's signing keys couldn't be read.")
    return keys


def keys_for(team, kid, fetch=None):
    fetch = fetch or (lambda url: net.fetch(url, timeout=10))
    with _lock:
        entry = _keys.get(team)
    fresh = entry and time.time() - entry["t"] < 3600
    if entry and fresh and kid in entry["keys"]:
        return entry["keys"][kid]
    if entry and time.time() - entry["t"] < 30 and kid not in entry["keys"]:
        raise Denied("Signed with a key Cloudflare doesn't list.")   # don't refetch on every bad token
    keys = _fetch_keys(team, fetch)
    with _lock:
        _keys[team] = {"t": time.time(), "keys": keys}
    if kid not in keys:
        raise Denied("Signed with a key Cloudflare doesn't list.")
    return keys[kid]


def rsa_verify(n, e, message, signature):
    size = (n.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    em = pow(int.from_bytes(signature, "big"), e, n).to_bytes(size, "big")
    digest = SHA256_PREFIX + hashlib.sha256(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return hmac.compare_digest(em, expected)


def verify(token, team, aud, fetch=None, now=None):
    """The token's claims when it is valid for this team and application; raises Denied otherwise."""
    if not token or not team or not aud:
        raise Denied("Not signed in through Cloudflare.")
    parts = token.split(".")
    if len(parts) != 3:
        raise Denied("Malformed login token.")
    try:
        header = json.loads(_b64(parts[0]))
        claims = json.loads(_b64(parts[1]))
        sig = _b64(parts[2])
    except (ValueError, TypeError):
        raise Denied("Malformed login token.")
    if header.get("alg") != "RS256":
        raise Denied("Unexpected signature type.")
    n, e = keys_for(team, header.get("kid"), fetch)
    if not rsa_verify(n, e, f"{parts[0]}.{parts[1]}".encode(), sig):
        raise Denied("The login token's signature doesn't match.")
    now = now or time.time()
    auds = claims.get("aud")
    auds = auds if isinstance(auds, list) else [auds]
    if aud not in auds:
        raise Denied("The login token is for a different application.")
    if claims.get("iss") != f"https://{team}":
        raise Denied("The login token comes from a different Cloudflare team.")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < now - 30:
        raise Denied("The login has expired.")
    if isinstance(claims.get("nbf"), (int, float)) and claims["nbf"] > now + 30:
        raise Denied("The login token isn't valid yet.")
    return claims
