"""HTTP downloads that also work on PCs where Python can't verify a site's certificate chain.

Python's TLS does not fetch missing intermediate certificates the way Windows does, so on some
PCs (and behind some security software) a perfectly good HTTPS site fails with
CERTIFICATE_VERIFY_FAILED. In that case the request is retried with curl, which ships with
Windows 10 and later and uses Windows' own certificate handling. Verification stays on either way.
"""
import base64
import ipaddress
import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request

UA = {"User-Agent": "OrbisFox"}
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# Adapters that are never the home network, even when Windows calls them physical.
NOT_LAN = ("vpn", "tap-", "tap ", "wireguard", "wintun", "nordlynx", "openvpn", "tailscale", "zerotier", "hamachi",
           "anyconnect", "fortinet", "forticlient", "globalprotect", "pangp", "mullvad", "proton", "expressvpn",
           "surfshark", "windscribe", "private internet access", "cisco", "juniper", "sonicwall", "hyper-v",
           "vethernet", "virtualbox", "vmware", "loopback", "bluetooth", "tunnel")
_lan = {"t": 0.0, "value": []}
_lan_lock = threading.Lock()


def _private_v4(ip):
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    return a.version == 4 and a.is_private and not a.is_loopback and not a.is_link_local


def _route_guess():
    """The address Windows would send internet traffic from. With a VPN on, that's the VPN's."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # no packet is sent; picks the outgoing interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def _windows_adapters():
    """[{ip, name, desc, gw}] for the PC's physical network adapters that are up."""
    script = """
$ErrorActionPreference = 'SilentlyContinue'
$gw = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | ForEach-Object { $_.ifIndex })
$out = @()
foreach ($a in @(Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' })) {
  foreach ($ip in @(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4)) {
    $out += @{ ip = $ip.IPAddress; name = $a.Name; desc = $a.InterfaceDescription; gw = ($gw -contains $a.ifIndex) }
  }
}
ConvertTo-Json -Compress -InputObject @($out)
"""
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                       capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
    data = json.loads((r.stdout or "").strip() or "[]")
    return data if isinstance(data, list) else [data]


def pick_lan(adapters, guess=None):
    """Home-network IPv4 addresses, best first: physical adapters with a gateway, then other physical
    ones; VPN and virtual adapters left out. Falls back to `guess` when Windows lists nothing."""
    good = []
    for a in adapters or []:
        ip = str(a.get("ip") or "")
        label = f"{a.get('name') or ''} {a.get('desc') or ''}".lower()
        if _private_v4(ip) and not any(w in label for w in NOT_LAN):
            good.append(((0 if a.get("gw") else 1, 0 if ip == guess else 1), ip))
    out = []
    for _, ip in sorted(good, key=lambda g: g[0]):
        if ip not in out:
            out.append(ip)
    if not out and guess and _private_v4(guess):
        out.append(guess)
    return out


def _refresh_lan():
    adapters = []
    if os.name == "nt":
        try:
            adapters = _windows_adapters()
        except (OSError, subprocess.SubprocessError, ValueError):
            adapters = []
    value = pick_lan(adapters, _route_guess())
    with _lan_lock:
        _lan.update(t=time.time(), value=value, busy=False)
    return value


def lan_addresses(max_age=300):
    """This PC's address(es) on the home network, for links other devices open.

    The usual trick (ask which interface reaches the internet) gives the VPN's address while a VPN
    is on, which other PCs at home can't reach. On Windows the physical adapters are asked instead.
    That takes a few seconds, so after the first answer a stale one is refreshed in the background."""
    with _lan_lock:
        have, age = _lan["value"], time.time() - _lan["t"]
        if have and age < max_age:
            return list(have)
        if have and not _lan.get("busy"):
            _lan["busy"] = True
            threading.Thread(target=_refresh_lan, name="lan-addresses", daemon=True).start()
        if have:
            return list(have)
    return list(_refresh_lan())


def _cert_problem(e):
    reason = getattr(e, "reason", e)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(e)


def _curl():
    return shutil.which("curl.exe" if os.name == "nt" else "curl")


def fetch(url, timeout=20):
    """Returns the response body as bytes."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return r.read()
    except urllib.error.URLError as e:
        curl = _curl()
        if not (_cert_problem(e) and curl):
            raise
        out = subprocess.run([curl, "-fsSL", "-A", "OrbisFox", "--max-time", str(timeout), url],
                             capture_output=True, timeout=timeout + 5, creationflags=NO_WINDOW)
        if out.returncode != 0:
            raise RuntimeError(out.stderr.decode("utf-8", "replace").strip() or f"curl failed ({out.returncode})")
        return out.stdout


def request(method, url, headers=None, body=None, timeout=30):
    """Any HTTP method. Returns (status, body bytes) for every answer, errors included.
    Secrets in headers never reach a command line: curl reads them from a temporary file."""
    hdrs = dict(UA, **(headers or {}))
    try:
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except urllib.error.URLError as e:
        curl = _curl()
        if not (_cert_problem(e) and curl):
            raise
    import tempfile
    tmp = tempfile.mkdtemp(prefix="orbisfox-http-")
    try:
        hfile = os.path.join(tmp, "h")
        with open(hfile, "w", encoding="utf-8") as f:
            f.write("".join(f"{k}: {v}\n" for k, v in hdrs.items()))
        args = [curl, "-sS", "-X", method, "--max-time", str(timeout), "-H", f"@{hfile}",
                "-w", "\n%{http_code}", url]
        if body is not None:
            bfile = os.path.join(tmp, "b")
            with open(bfile, "wb") as f:
                f.write(body)
            args[-1:-1] = ["--data-binary", f"@{bfile}"]
        out = subprocess.run(args, capture_output=True, timeout=timeout + 10, creationflags=NO_WINDOW)
        if out.returncode != 0:
            raise RuntimeError(out.stderr.decode("utf-8", "replace").strip() or f"curl failed ({out.returncode})")
        data, _, code = out.stdout.rpartition(b"\n")
        return int(code or 0), data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def download(url, dest, timeout=600):
    """Saves a URL to a file."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
    except urllib.error.URLError as e:
        curl = _curl()
        if not (_cert_problem(e) and curl):
            raise
        out = subprocess.run([curl, "-fsSL", "-A", "OrbisFox", "--max-time", str(timeout), "-o", dest, url],
                             capture_output=True, timeout=timeout + 10, creationflags=NO_WINDOW)
        if out.returncode != 0:
            raise RuntimeError(out.stderr.decode("utf-8", "replace").strip() or f"curl failed ({out.returncode})")
