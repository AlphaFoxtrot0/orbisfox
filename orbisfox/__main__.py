"""Start OrbisFox:  python -m orbisfox  [--background] [--port N] [--no-window]
                    [--install-shortcuts | --remove-shortcuts]
                    [--set-password | --device-code | --unlock | --devices | --revoke ID]

The last group works on the OrbisFox already running on this PC, so a server without a screen can be
managed over SSH. Run them as the same user as OrbisFox (and with the same --data, if you use it).

Only one OrbisFox runs per PC: starting it again just opens another window on the running one.
Closing the window leaves OrbisFox (and the Hytale server) running; use Quit in the panel's menu
to stop both.
"""
import argparse
import getpass
import json
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request

from . import __version__, desktop, devices, storage
from .settings import APP_DIR, DATA_DIR, Settings


def _running_instance(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=1.5) as r:
            return json.load(r).get("app") == "OrbisFox"
    except (OSError, ValueError):
        return False


def _ask(port, data_dir, body):
    """Sends a command to the OrbisFox running here, which knows it's us by panel.key."""
    key = devices.read_key(data_dir)
    if not key:
        raise RuntimeError(f"Can't read OrbisFox's key in {data_dir}. Run this as the user OrbisFox runs as, while it's running.")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/local", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "X-OrbisFox-Key": key})
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never through a proxy
    try:
        with direct.open(req, timeout=10) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error")
        except ValueError:
            msg = None
        raise RuntimeError(msg or f"OrbisFox answered with an error ({e.code}).")
    except OSError as e:
        raise RuntimeError(f"OrbisFox isn't answering on port {port}: {e}")


def _new_password():
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    pw = getpass.getpass("New panel password (at least 8 characters): ")
    if getpass.getpass("Again: ") != pw:
        raise RuntimeError("Those didn't match. Nothing was changed.")
    return pw


def _command(args, port, data_dir):
    day = "%Y-%m-%d %H:%M"
    if args.set_password:
        _ask(port, data_dir, {"do": "devices"})     # fail before asking for a password
        _ask(port, data_dir, {"do": "password", "password": _new_password()})
        print("Password saved. Devices you already trust stay signed in; see --devices.")
    elif args.device_code:
        waiting = _ask(port, data_dir, {"do": "devices"})["waiting"]
        if not waiting:
            print("No device is waiting. Enter the panel password on the new device first, then run this again.")
        for w in waiting:
            print(f"{w['code']}   {w['name']} ({w['ip']}), until {time.strftime('%H:%M', time.localtime(w['expires']))}")
    elif args.unlock:
        code = _ask(port, data_dir, {"do": "unlock"})["code"]
        print(f"{code}   works once, in the next 10 minutes. It lets that device change protected settings for 15 minutes.")
    elif args.devices:
        found = _ask(port, data_dir, {"do": "devices"})["devices"]
        for d in found:
            print(f"{d['id']}  {d['name']}  last seen {time.strftime(day, time.localtime(d['last_seen']))}, "
                  f"trusted until {time.strftime(day, time.localtime(d['expires']))}")
        if not found:
            print("No trusted devices.")
    else:
        print(f"{_ask(port, data_dir, {'do': 'revoke', 'id': args.revoke})['name']} is no longer trusted.")


def _open_window(port, data_dir):
    """Opens the panel on this PC, signed in with a one-use ticket."""
    url = f"http://127.0.0.1:{port}/"
    try:
        url += "#ticket=" + _ask(port, data_dir, {"do": "ticket"})["ticket"]
    except RuntimeError as e:
        print(f"{e} The panel will ask you to sign in.", file=sys.stderr)
    desktop.open_window(url, data_dir)


def _prepare_demo(data_dir):
    from . import demo
    demo.prepare(data_dir)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orbisfox", description="OrbisFox - Hytale server manager")
    ap.add_argument("--background", action="store_true", help="start without opening a window")
    ap.add_argument("--no-window", action="store_true", help="same as --background")
    ap.add_argument("--port", type=int, help="panel port (default from settings, 8765)")
    ap.add_argument("--data", help="data folder (default: %%LOCALAPPDATA%%\\OrbisFox)")
    ap.add_argument("--demo", action="store_true",
                    help="try OrbisFox with a pretend server (separate data folder, port 8770)")
    ap.add_argument("--after-update", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--install-shortcuts", action="store_true")
    ap.add_argument("--remove-shortcuts", action="store_true")
    cmd = ap.add_mutually_exclusive_group()
    cmd.add_argument("--set-password", action="store_true", help="set the panel password")
    cmd.add_argument("--device-code", action="store_true", help="show the code for a device that is signing in")
    cmd.add_argument("--unlock", action="store_true", help="get a code for changing protected settings from another device")
    cmd.add_argument("--devices", action="store_true", help="list trusted devices")
    cmd.add_argument("--revoke", metavar="ID", help="stop trusting a device")
    ap.add_argument("--version", action="version", version=f"OrbisFox {__version__}")
    args = ap.parse_args(argv)

    if args.install_shortcuts:
        app_dir = APP_DIR
        if storage.is_temporary():
            # Opened from inside the downloaded ZIP: Windows deletes that folder later.
            app_dir = storage.install_copy(storage.standard_install_dir())
            print(f"This copy was in a temporary folder, so OrbisFox was installed in {app_dir}")
        for p in desktop.make_shortcuts(app_dir):
            print("Created", p)
        return 0
    if args.remove_shortcuts:
        desktop.remove_shortcuts()
        print("Removed OrbisFox shortcuts.")
        return 0

    custom = bool(args.data or os.environ.get("ORBISFOX_DATA"))
    data_dir = args.data or os.environ.get("ORBISFOX_DATA") or DATA_DIR
    if args.demo:
        data_dir = args.data or os.path.join(APP_DIR, "data-demo")
        _prepare_demo(data_dir)
        args.port = args.port or 8770
    standard = not (custom or args.demo)

    # The port comes from the settings, which may still be in the old place (inside the program folder).
    sfile = os.path.join(data_dir, "settings.json")
    if standard and not os.path.exists(sfile) and os.path.exists(os.path.join(storage.LEGACY_DATA_DIR, "settings.json")):
        sfile = os.path.join(storage.LEGACY_DATA_DIR, "settings.json")
    port = args.port or int(Settings(sfile)["panel"].get("port", 8765))
    if args.set_password or args.device_code or args.unlock or args.devices or args.revoke:
        try:
            _command(args, port, data_dir)
        except RuntimeError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    show = not (args.background or args.no_window)
    url = f"http://127.0.0.1:{port}/"
    if args.after_update:
        # The old OrbisFox is still shutting down: wait for it to let go of the port (and its files).
        for _ in range(60):
            if not _running_instance(port):
                break
            time.sleep(0.5)
    if _running_instance(port):
        if show:
            _open_window(port, data_dir)
        return 0

    moved = None
    if standard:
        moved = storage.migrate_legacy(data_dir)
        newer = storage.newer_copy(data_dir, __version__)
        if newer:
            # This copy is older than the one that used this data last (an old shortcut or a second
            # download): start that one instead, so updates are never undone.
            import subprocess
            flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0
            subprocess.Popen([desktop._pythonw(), os.path.join(newer, "orbisfox.pyw")] +
                             [a for a in (argv if argv is not None else sys.argv[1:]) if a != "--after-update"],
                             cwd=newer, creationflags=flags, close_fds=True)
            return 0
    os.makedirs(data_dir, exist_ok=True)
    if sys.stderr is None or sys.executable.lower().endswith("pythonw.exe"):
        log = open(os.path.join(data_dir, "orbisfox-errors.log"), "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log

    from .core import Core
    from .httpd import PanelServer
    from .routes import router

    core = Core(data_dir)
    panel = PanelServer(core, router)
    lan = bool(core.settings["panel"].get("lan")) and bool(core.settings["panel"].get("password_hash"))
    try:
        panel.start(port, lan)
    except OSError as e:
        print(f"OrbisFox could not open port {port}: {e}", file=sys.stderr)
        return 1
    core.log_app(f"OrbisFox {__version__} is running at {url}" + (" (also on your network)" if lan else ""))
    if moved:
        core.log_app(moved + ".")
    for msg in core.settings.recovered:
        core.log_app(msg, level="warn")
    if core.settings.load_problem:
        core.log_app("OrbisFox couldn't read its settings and started with defaults. " + core.settings.load_problem,
                     level="error")
    if standard:
        try:
            storage.register(data_dir, __version__)
        except OSError:
            pass
        if not storage.is_temporary():
            def fix():
                changed = desktop.fix_shortcuts()
                if changed:
                    core.log_app("Pointed the OrbisFox shortcuts at this copy: " + ", ".join(changed))
            threading.Thread(target=fix, daemon=True).start()
    core.argv = list(argv if argv is not None else sys.argv[1:])
    core.start_threads()
    from .selfupdate import resume_server_if_asked
    threading.Thread(target=resume_server_if_asked, args=(core,), daemon=True).start()
    if show:
        _open_window(port, data_dir)
    else:
        print(f"OrbisFox is running at {url}")

    stop = threading.Event()

    def on_signal(*_):
        stop.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, on_signal)
        except (ValueError, OSError):
            pass
    try:
        while not stop.wait(1):
            pass
    finally:
        core.shutdown()
        panel.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
