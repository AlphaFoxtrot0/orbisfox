"""Desktop integration: the app window, shortcuts and starting with Windows."""
import os
import shutil
import subprocess
import sys
import time
import webbrowser

from .settings import APP_DIR, DATA_DIR, Settings

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
ICON = os.path.join(APP_DIR, "assets", "orbisfox.ico")


def _browser():
    """Chrome if installed (already set up on most PCs, and it honours --no-first-run), else Edge,
    for a chromeless app window."""
    chrome, edge = [], []
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                chrome.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
                edge.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
    else:
        chrome += [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser")]
        edge += [shutil.which("microsoft-edge")]
    return next((c for c in chrome + edge if c and os.path.isfile(c)), None)


def open_window(url, data_dir=None):
    """Opens the panel. Settings "window": "app" (default, a chromeless browser window), "browser"
    (a tab in your normal browser). Use --background to start without a window. Repeat requests
    within a few seconds are ignored, so double-clicking the shortcut doesn't stack windows."""
    data_dir = data_dir or DATA_DIR
    mode = Settings(os.path.join(data_dir, "settings.json")).get("window", "app")
    stamp = os.path.join(data_dir, "window.opened")
    try:
        if time.time() - os.path.getmtime(stamp) < 6:
            return
    except OSError:
        pass
    try:
        os.makedirs(data_dir, exist_ok=True)
        with open(stamp, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass
    exe = _browser() if mode == "app" else None
    if not exe:
        webbrowser.open(url)
        return
    profile = os.path.join(data_dir, "window")
    os.makedirs(profile, exist_ok=True)
    # A "First Run" file tells Chromium-based browsers this profile is already set up, so they skip
    # their welcome and sign-in windows.
    try:
        open(os.path.join(profile, "First Run"), "a").close()
    except OSError:
        pass
    subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1500,940",
                      "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-features=Translate",
                      "--hide-crash-restore-bubble"],
                     creationflags=NO_WINDOW, close_fds=True)


def _pythonw():
    exe = sys.executable
    if os.name == "nt" and os.path.basename(exe).lower() == "python.exe":
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(w):
            return w
    return exe


def _shortcut(path, args, description, app_dir=APP_DIR):
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:OF_LNK);"
        "$s.TargetPath=$env:OF_TARGET;$s.Arguments=$env:OF_ARGS;$s.WorkingDirectory=$env:OF_DIR;"
        "$s.IconLocation=$env:OF_ICON;$s.Description=$env:OF_DESC;$s.Save()"
    )
    env = dict(os.environ, OF_LNK=path, OF_TARGET=_pythonw(), OF_ARGS=args, OF_DIR=app_dir,
               OF_ICON=os.path.join(app_dir, "assets", "orbisfox.ico"), OF_DESC=description)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env,
                   capture_output=True, creationflags=NO_WINDOW, check=False)


def desktop_dir():
    """The real Desktop folder (OneDrive may have moved it)."""
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(520)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and buf.value:
                return buf.value
        except (OSError, AttributeError):
            pass
    return os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), "Desktop")


def startup_link():
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs",
                        "Startup", "OrbisFox.lnk")


def _links():
    return {"desktop": os.path.join(desktop_dir(), "OrbisFox.lnk"),
            "menu": os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs",
                                 "OrbisFox.lnk"),
            "startup": startup_link()}


def _args_for(kind, app_dir):
    pyw = f'"{os.path.join(app_dir, "orbisfox.pyw")}"'
    return pyw + (" --background" if kind == "startup" else "")


DESCRIPTIONS = {"desktop": "OrbisFox - Hytale server manager", "menu": "OrbisFox - Hytale server manager",
                "startup": "Start OrbisFox (Hytale server manager) in the background"}


def set_startup(on, app_dir=APP_DIR):
    if os.name != "nt":
        return
    link = startup_link()
    if on:
        _shortcut(link, _args_for("startup", app_dir), DESCRIPTIONS["startup"], app_dir)
    elif os.path.exists(link):
        os.remove(link)


def make_shortcuts(app_dir=APP_DIR):
    if os.name != "nt":
        return []
    made = []
    for kind in ("desktop", "menu"):
        link = _links()[kind]
        if os.path.isdir(os.path.dirname(link)):
            _shortcut(link, _args_for(kind, app_dir), DESCRIPTIONS[kind], app_dir)
            made.append(link)
    return made


def shortcut_targets():
    """{link path: its arguments} for the OrbisFox shortcuts that exist."""
    if os.name != "nt":
        return {}
    links = [p for p in _links().values() if os.path.exists(p)]
    if not links:
        return {}
    ps = (r"foreach ($p in ($env:OF_LNKS -split '\|')) { $s=(New-Object -ComObject WScript.Shell).CreateShortcut($p);"
          " Write-Output ($p + [char]9 + $s.Arguments) }")
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                         env=dict(os.environ, OF_LNKS="|".join(links)), capture_output=True, text=True,
                         creationflags=NO_WINDOW, check=False)
    res = {}
    for line in (out.stdout or "").splitlines():
        path, _, args = line.partition("\t")
        if path:
            res[path] = args
    return res


def fix_shortcuts(app_dir=APP_DIR):
    """Points existing OrbisFox shortcuts at this copy. A shortcut to an older or deleted copy would
    otherwise start that copy (without this one's updates). Returns the shortcuts it changed."""
    pyw = os.path.normcase(os.path.join(app_dir, "orbisfox.pyw"))
    fixed = []
    current = shortcut_targets()
    for kind, link in _links().items():
        if link in current and pyw not in os.path.normcase(current[link]):
            _shortcut(link, _args_for(kind, app_dir), DESCRIPTIONS[kind], app_dir)
            fixed.append(link)
    return fixed


def remove_shortcuts():
    for link in _links().values():
        if os.path.exists(link):
            os.remove(link)
