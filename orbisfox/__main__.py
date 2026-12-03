"""Start OrbisFox:  python -m orbisfox  [--background] [--port N] [--no-window]
                    [--install-shortcuts | --remove-shortcuts]

Only one OrbisFox runs per PC: starting it again just opens another window on the running one.
Closing the window leaves OrbisFox (and the Hytale server) running; use Quit in the panel's menu
to stop both.
"""
import argparse
import json
import os
import signal
import sys
import threading
import urllib.request

from . import __version__, desktop, storage
from .settings import APP_DIR, DATA_DIR, Settings


def _running_instance(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=1.5) as r:
            return json.load(r).get("app") == "OrbisFox"
    except (OSError, ValueError):
        return False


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
    show = not (args.background or args.no_window)
    url = f"http://127.0.0.1:{port}/"
    if args.after_update:
        # The old OrbisFox is still shutting down: wait for it to let go of the port (and its files).
        import time
        for _ in range(60):
            if not _running_instance(port):
                break
            time.sleep(0.5)
    if _running_instance(port):
        if show:
            desktop.open_window(url, data_dir)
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
        desktop.open_window(url, data_dir)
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
