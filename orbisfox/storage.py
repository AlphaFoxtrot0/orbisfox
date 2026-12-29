"""Where OrbisFox keeps its data, and saving it so nothing is lost.

Data lives in one per-user folder, not inside the program folder:
    Windows   %LOCALAPPDATA%\\OrbisFox
    Linux     ~/.local/share/orbisfox
So every copy of OrbisFox (a re-download, a second unzip) finds the same settings, map and stats,
and an update can never touch them. OrbisFox 1.3.0 and older kept a "data" folder next to the
program; it is moved here the first time a newer version starts. Put a file named "portable.txt" in
the program folder to keep data next to the program instead.

Saving: every important file is written to a temporary file, flushed to the disk, then swapped in,
with the previous version kept as <name>.bak. A power cut or a killed process leaves either the old
or the new file, never half of one, and a damaged file is set aside and the backup used instead.
A file that can't be read is never silently replaced with defaults.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEGACY_DATA_DIR = os.path.join(APP_DIR, "data")
_io_lock = threading.Lock()


def default_data_dir():
    if os.path.isfile(os.path.join(APP_DIR, "portable.txt")):
        return LEGACY_DATA_DIR
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "OrbisFox")
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "orbisfox")


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# ------------------------------------------------------------------------------------ safe files
class Unreadable(Exception):
    """The file exists but neither it nor its backup could be read."""


def _private(path, flags):
    fd = os.open(path, flags, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)    # also when a leftover file was already there
    return fd


def make_private(data_dir):
    """Creates the data folder, and closes off files that OrbisFox before 1.4 left readable to every
    user of a Linux PC."""
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    if os.name == "nt":
        return
    for name in ("settings.json", "settings.json.bak", "players.json", "players.json.bak", "orbisfox.log"):
        try:
            os.chmod(os.path.join(data_dir, name), 0o600)
        except OSError:
            pass


def write_json(path, data, backup=True, indent=None):
    """Writes atomically and durably; keeps the previous version as path.bak."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    raw = json.dumps(data, indent=indent, separators=None if indent else (",", ":"))
    with _io_lock:
        # Only this user may read it: settings hold the Cloudflare tokens and the password's hash.
        # (On Windows the profile folder already sees to that.)
        with open(tmp, "w", encoding="utf-8", opener=_private) as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if backup and os.path.exists(path):
            _retry(lambda: os.replace(path, path + ".bak"))
        _retry(lambda: os.replace(tmp, path))


def _retry(fn, tries=20):
    # Antivirus and backup tools briefly lock files on Windows; wait a moment rather than fail.
    for i in range(tries):
        try:
            return fn()
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.1)


def _load(path):
    for i in range(15):
        try:
            with open(path, encoding="utf-8-sig") as f:
                return json.load(f)
        except PermissionError:
            time.sleep(0.2)          # locked for a moment: try again
        except ValueError:
            raise
    raise PermissionError(f"{path} stayed locked")


def read_json(path, default=None, log=None):
    """The file's data; its .bak when the file is missing or damaged; `default` when neither exists.
    Raises Unreadable when something is there but can't be read (the damaged file is set aside first,
    so it is never overwritten)."""
    log = log or (lambda m: None)
    exists = os.path.exists(path)
    if exists:
        try:
            return _load(path)
        except (ValueError, OSError) as e:
            problem = e
    bak = path + ".bak"
    if os.path.exists(bak):
        try:
            data = _load(bak)
            if exists:
                aside = _set_aside(path)
                log(f"{os.path.basename(path)} was damaged ({problem}); restored the previous version. "
                    f"The damaged file is kept as {os.path.basename(aside)}.")
            else:
                log(f"{os.path.basename(path)} was missing; restored the previous version.")
            write_json(path, data, backup=False)
            return data
        except (ValueError, OSError):
            pass
    if not exists:
        return default
    aside = _set_aside(path)
    raise Unreadable(f"{os.path.basename(path)} couldn't be read ({problem}). It was kept as {aside}.")


def _set_aside(path):
    aside = f"{path}.damaged-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        os.replace(path, aside)
    except OSError:
        try:
            shutil.copy2(path, aside)
        except OSError:
            pass
    return aside


# ------------------------------------------------------------------------------------ moving in
def migrate_legacy(data_dir, legacy=LEGACY_DATA_DIR):
    """Moves a data folder from inside the program folder (OrbisFox 1.3.0 and older) to `data_dir`.
    Returns a message when it moved something."""
    if _same(legacy, data_dir) or not os.path.isfile(os.path.join(legacy, "settings.json")):
        return None
    if os.path.isfile(os.path.join(data_dir, "settings.json")):
        return None      # the per-user folder is already in use; leave the old one alone
    os.makedirs(data_dir, exist_ok=True)
    moved, kept, backups_left = [], [], None
    for name in os.listdir(legacy):
        if name in ("window", "update") or name.endswith((".pid", ".tmp")):
            continue     # the browser window's profile is rebuilt; temporary files aren't needed
        if name == "backups" and not is_temporary(legacy):
            backups_left = os.path.join(legacy, name)   # can be gigabytes: leave them and point at them
            continue
        src, dst = os.path.join(legacy, name), os.path.join(data_dir, name)
        if os.path.exists(dst):
            kept.append(name)
            continue
        try:
            shutil.move(src, dst)
            moved.append(name)
        except OSError:
            try:
                (shutil.copytree if os.path.isdir(src) else shutil.copy2)(src, dst)
                moved.append(name)
            except OSError:
                kept.append(name)
    if backups_left:
        sfile = os.path.join(data_dir, "settings.json")
        try:
            st = read_json(sfile, {}) or {}
            if not (st.get("backups") or {}).get("dir"):
                st.setdefault("backups", {})["dir"] = backups_left
                write_json(sfile, st, indent=2)
        except (Unreadable, OSError):
            pass
    try:
        with open(os.path.join(legacy, "MOVED.txt"), "w", encoding="utf-8") as f:
            f.write(f"OrbisFox now keeps its settings, map and stats in:\n{data_dir}\n\n"
                    + (f"Your backups stay here, in {backups_left}; OrbisFox's settings point to them.\n"
                       if backups_left else "")
                    + "Anything else left in this folder wasn't needed or couldn't be moved.\n")
    except OSError:
        pass
    return f"Moved OrbisFox's data from {legacy} to {data_dir}" + (f" (left behind: {', '.join(kept)})" if kept else "")


# ------------------------------------------------------------------------------------ which copy
def is_temporary(path=APP_DIR):
    """True for a copy Windows will delete later: inside the temp folder, typically because it was
    started from inside a ZIP in Explorer."""
    p = os.path.normcase(os.path.abspath(path))
    temps = {os.path.normcase(os.path.abspath(tempfile.gettempdir()))}
    for var in ("TEMP", "TMP"):
        if os.environ.get(var):
            temps.add(os.path.normcase(os.path.abspath(os.environ[var])))
    if any(p == t or p.startswith(t + os.sep) for t in temps):
        return True
    return bool(re.search(r"[\\/](temp\d*_[^\\/]*\.zip|inetcache)[\\/]", p, re.I))


def version_at(app_dir):
    try:
        with open(os.path.join(app_dir, "orbisfox", "__init__.py"), encoding="utf-8") as f:
            m = re.search(r'__version__\s*=\s*"([^"]+)"', f.read())
        return m.group(1) if m else None
    except OSError:
        return None


def _vkey(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def newer_copy(data_dir, version, app_dir=APP_DIR):
    """The folder of a newer OrbisFox that used this data before (so this older copy should hand
    over to it), or None."""
    reg = read_json(os.path.join(data_dir, "app.json"), {}) if os.path.isdir(data_dir) else {}
    other = (reg or {}).get("app_dir")
    if not other or _same(other, app_dir) or not os.path.isfile(os.path.join(other, "orbisfox.pyw")):
        return None
    theirs = version_at(other)
    return other if theirs and _vkey(theirs) > _vkey(version) else None


def register(data_dir, version, app_dir=APP_DIR):
    """Records which copy of OrbisFox uses this data (a temporary copy never takes over the record
    from a lasting one)."""
    path = os.path.join(data_dir, "app.json")
    reg = read_json(path, {}) or {}
    other = reg.get("app_dir")
    if other and not _same(other, app_dir) and os.path.isfile(os.path.join(other, "orbisfox.pyw")) \
            and is_temporary(app_dir) and not is_temporary(other):
        return
    write_json(path, {"app_dir": app_dir, "version": version, "t": time.time(),
                      "python": sys.executable}, backup=False)


# ------------------------------------------------------------------------------------ other copies
def find_other_data(data_dir, budget_s=4.0):
    """Data folders of other OrbisFox copies on this PC (newest first), for restoring settings that
    stayed behind in another copy. Looks in the usual places for <copy>/data/settings.json."""
    home = os.path.expanduser("~")
    roots = [(tempfile.gettempdir(), 4), (os.path.join(home, "Downloads"), 3), (os.path.join(home, "Desktop"), 3),
             (os.path.join(home, "OneDrive", "Desktop"), 3), (os.path.join(home, "Documents"), 3), (home, 2)]
    if os.name == "nt":
        roots += [(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"), 2),
                  ((os.environ.get("SystemDrive", "C:") + "\\"), 2)]
    skip = {"appdata", "windows", "program files", "program files (x86)", "programdata", "node_modules",
            ".git", "$recycle.bin", "system volume information", "__pycache__"}
    end = time.time() + budget_s
    found, seen = [], set()
    for root, depth in roots:
        stack = [(root, 0)]
        while stack and time.time() < end:
            d, lvl = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            names = {e.name.lower() for e in entries}
            if "orbisfox.pyw" in names and "data" in names:
                ddir = os.path.join(d, "data")
                key = os.path.normcase(os.path.abspath(ddir))
                if key not in seen and not _same(ddir, data_dir) and os.path.isfile(os.path.join(ddir, "settings.json")):
                    seen.add(key)
                    found.append(_describe(ddir, d))
                continue
            if lvl >= depth:
                continue
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False) and e.name.lower() not in skip and not e.name.startswith("."):
                        stack.append((e.path, lvl + 1))
                except OSError:
                    pass
    found.sort(key=lambda x: x["modified"] or 0, reverse=True)
    return found


def _describe(ddir, app_dir):
    path = os.path.join(ddir, "settings.json")
    try:
        s = _load(path)
    except (ValueError, OSError):
        s = {}
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = None
    return {"path": ddir, "app_dir": app_dir, "version": version_at(app_dir), "modified": mtime,
            "server_dir": s.get("server_dir") or "", "temporary": is_temporary(app_dir),
            "map": os.path.isdir(os.path.join(ddir, "map")), "players": os.path.isfile(os.path.join(ddir, "players.json"))}


def adopt(src, data_dir):
    """Copies another copy's data into `data_dir`. What was there before is kept in
    data_dir/replaced-<time>. OrbisFox must restart afterwards."""
    if _same(src, data_dir) or not os.path.isfile(os.path.join(src, "settings.json")):
        raise ValueError("That folder doesn't hold OrbisFox settings.")
    keep = os.path.join(data_dir, f"replaced-{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(keep, exist_ok=True)
    for name in os.listdir(data_dir):
        if name.startswith("replaced-") or name in ("window", "orbisfox-errors.log") or name.endswith(".pid"):
            continue
        try:
            shutil.move(os.path.join(data_dir, name), os.path.join(keep, name))
        except OSError:
            pass
    for name in os.listdir(src):
        if name in ("window", "update", "app.json") or name.endswith((".pid", ".tmp")):
            continue
        s, d = os.path.join(src, name), os.path.join(data_dir, name)
        if os.path.exists(d):
            continue
        (shutil.copytree if os.path.isdir(s) else shutil.copy2)(s, d)
    return keep


def install_copy(dest):
    """Copies this OrbisFox to a lasting folder (used when it runs from a temporary one)."""
    if _same(dest, APP_DIR):
        return dest
    ignore = shutil.ignore_patterns("data", "data-demo", "__pycache__", "*.pyc", ".git")
    if os.path.isdir(dest):
        for name in os.listdir(APP_DIR):
            if name in ("data", "data-demo", "__pycache__", ".git"):
                continue
            s, d = os.path.join(APP_DIR, name), os.path.join(dest, name)
            if os.path.isdir(s):
                shutil.copytree(s, d, ignore=ignore, dirs_exist_ok=True)
            else:
                shutil.copy2(s, d)
    else:
        shutil.copytree(APP_DIR, dest, ignore=ignore)
    return dest


def standard_install_dir():
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", "OrbisFox")
    return os.path.join(os.path.expanduser("~"), ".local", "lib", "orbisfox")
