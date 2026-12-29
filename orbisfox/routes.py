"""The panel's JSON API. Every handler gets (core, body, query) and returns something JSON-able."""
import os
import threading
import time

from . import __version__, hytale, watchdog as wdmod
from .httpd import ApiError, Router

r = Router()


def _q(query, key, default=None):
    v = query.get(key)
    return v[0] if v else default


def _server_pc(query, what):
    """For anything that decides what runs on the server PC, or shows its files."""
    if not _q(query, "_local"):
        raise ApiError(403, f"{what} needs a code from the server PC.", needs="unlock")


def _need_running(core):
    if not core.server.running:
        raise ApiError(409, "Start the server first.")


# ------------------------------------------------------------------------------- state
@r.get("/api/state")
def state(core, body, query):
    return core.snapshot()


# ------------------------------------------------------------------------------- server control
@r.post("/api/server/start")
def server_start(core, body, query):
    if core.orphan:
        raise ApiError(409, "A server from an earlier OrbisFox session is still running. Stop it first.")
    core.server.start("started from the panel", force=bool(body.get("force")))


@r.post("/api/server/stop")
def server_stop(core, body, query):
    core.server.schedule("stop", int(body.get("warn_seconds") or 0), "stopped from the panel", kind="panel")


@r.post("/api/server/restart")
def server_restart(core, body, query):
    if not core.server.alive:
        core.server.start("restart from the panel")
        return
    core.server.schedule("restart", int(body.get("warn_seconds") or 0), "restarted from the panel", kind="panel")


@r.post("/api/server/cancel")
def server_cancel(core, body, query):
    core.server.cancel_pending()


@r.post("/api/server/test-sound")
def server_test_sound(core, body, query):
    if not core.server.running or not core.bridge.connected:
        raise ApiError(409, "The server must be running with the OrbisFox Bridge plugin connected.")
    if not core.players.online:
        raise ApiError(409, "Nobody is online to hear it.")
    core.server.warning_sound(force=True)


@r.post("/api/server/kill")
def server_kill(core, body, query):
    core.server.kill()


@r.post("/api/server/kill-orphan")
def server_kill_orphan(core, body, query):
    core.kill_orphan()


@r.post("/api/command")
def command(core, body, query):
    line = core.server.send(str(body.get("line") or ""))
    low = line.lower()
    if low.startswith(("op ", "whitelist", "ban ", "unban ", "perm ")):
        core.refresh_access_soon()
    return {"sent": line}


@r.post("/api/say")
def say(core, body, query):
    _need_running(core)
    return {"sent": core.server.say(body.get("message"), body.get("style") or "chat", body.get("level") or "")}


@r.post("/api/auth/login")
def auth_login(core, body, query):
    _need_running(core)
    core.server.send("auth login device", source="orbisfox")


@r.post("/api/auth/persist")
def auth_persist(core, body, query):
    _need_running(core)
    core.server.send("auth persistence Encrypted", source="orbisfox")


# ------------------------------------------------------------------------------- players
@r.post("/api/players/action")
def player_action(core, body, query):
    _need_running(core)
    name = hytale.player_arg(body.get("name"))
    act = body.get("action")
    sv = core.server
    if act == "kick":
        sv.send(f"kick {name}")
    elif act == "ban":
        reason = hytale.command_text(body.get("reason") or "")
        sv.send(f"ban {name}" + (f" {reason}" if reason else ""))
        core.refresh_access_soon()
    elif act == "unban":
        sv.send(f"unban {name}")
        core.refresh_access_soon()
    elif act == "op":
        # Hytale's op command only takes a UUID or the name of a player who is online right now.
        sv.send(f"op {'add' if body.get('on', True) else 'remove'} {_uuid_for(core, name, body.get('uuid'))}")
        core.refresh_access_soon()
    elif act == "whitelist":
        sv.send(f"whitelist {'add' if body.get('on', True) else 'remove'} {name}")
        core.refresh_access_soon()
    elif act == "gamemode":
        mode = str(body.get("mode") or "").lower()
        if mode not in hytale.GAMEMODES:
            raise ValueError("Game mode must be adventure or creative.")
        sv.send(f"gamemode {mode} {name}")
    elif act == "tp":
        if body.get("target"):
            sv.send(f"tp {name} {hytale.player_arg(body['target'])}")
        else:
            x, y, z = (float(body[k]) for k in ("x", "y", "z"))
            sv.send(f"tp {name} {x:g} {y:g} {z:g}")
    elif act == "give":
        item = str(body.get("item") or "").strip()
        if not hytale.ITEM_RE.match(item):
            raise ValueError("That is not a valid item id.")
        qty = max(1, min(9999, int(body.get("qty") or 1)))
        sv.send(f"give {name} {item} --quantity={qty}")
    elif act == "kill":
        sv.send(f"kill {name}")
    elif act == "respawn":
        sv.send(f"player respawn {name}")
    elif act == "locate":
        sv.send(f"whereami {name}")
    else:
        raise ValueError("Unknown player action.")


def _uuid_for(core, name, uuid=None):
    """A player's UUID from what OrbisFox and the server's save files know about them."""
    for cand in (uuid, name):
        if cand and hytale.UUID_RE.match(str(cand)):
            return str(cand).lower()
    found = core.players.uuid_of(name)
    if not found:
        core.players.scan_files()
        found = core.players.uuid_of(name)
    if not found:
        raise ValueError(f"OrbisFox doesn't know {name}'s UUID yet, and Hytale needs it to make someone an "
                         "operator while they're offline. Do it while they're online, or paste their UUID instead "
                         "of the name.")
    return found


@r.get("/api/stats")
def stats(core, body, query):
    return core.players.table()


# ------------------------------------------------------------------------------- access lists
@r.get("/api/access")
def access(core, body, query):
    return core.access_cache(fresh=True)


@r.post("/api/access/whitelist")
def access_whitelist(core, body, query):
    _need_running(core)
    act = body.get("action")
    if act in ("enable", "disable"):
        core.server.send(f"whitelist {act}")
    elif act in ("add", "remove"):
        core.server.send(f"whitelist {act} {hytale.player_arg(body.get('name'))}")
    else:
        raise ValueError("Unknown whitelist action.")
    core.refresh_access_soon()


# ------------------------------------------------------------------------------- remote viewing
def _cf_errors(fn):
    from .cloudflare import CloudflareError
    try:
        return fn()
    except CloudflareError as e:
        raise ApiError(409, str(e))
    except RuntimeError as e:
        raise ApiError(409, str(e))


@r.get("/api/remote")
def remote_status(core, body, query):
    return core.remote.status()


@r.post("/api/remote/setup")
def remote_setup(core, body, query):
    return _cf_errors(lambda: core.remote.setup(body.get("host"), body.get("owner"), body.get("token"),
                                                body.get("session_hours")))


@r.post("/api/remote/friend")
def remote_friend(core, body, query):
    if body.get("action") == "remove":
        return _cf_errors(lambda: core.remote.remove_friend(body.get("email")))
    return _cf_errors(lambda: core.remote.add_friend(body.get("email"), body.get("name")))


@r.post("/api/remote/enable")
def remote_enable(core, body, query):
    return _cf_errors(lambda: core.remote.set_enabled(bool(body.get("on"))))


@r.post("/api/remote/options")
def remote_options(core, body, query):
    return _cf_errors(lambda: core.remote.set_options(body.get("protocol"), body.get("origin")))


@r.post("/api/remote/remove")
def remote_remove(core, body, query):
    return _cf_errors(core.remote.remove_everything)


# ------------------------------------------------------------------------------- firewall
def _shared_ports(core):
    ports = []
    mp = core.settings.get("map", {})
    if mp.get("public"):
        ports.append(int(mp.get("port", 8767)))
    if core.settings["panel"].get("lan"):
        ports.append(int(core.settings["panel"].get("port", 8765)))
    return ports


@r.get("/api/firewall")
def firewall_status(core, body, query):
    from . import firewall
    return firewall.status(_shared_ports(core), max_age=0 if _q(query, "fresh") else 60)


@r.post("/api/firewall/allow")
def firewall_allow(core, body, query):
    from . import firewall
    try:
        st = firewall.allow(_shared_ports(core))
    except RuntimeError as e:
        raise ApiError(409, str(e))
    core.log_app("Windows Firewall now lets devices on your network reach port " +
                 ", ".join(str(p) for p in st["ports"]) + ".")
    return st


# ------------------------------------------------------------------------------- world
WORLD_NAME_MAX = 40


def _sync_world_names(core, sd):
    if core.settings.adopt_world_names(hytale.world_display_names(sd)):
        core.hub.publish("settings", core.settings.public())


@r.post("/api/world/name")
def world_name(core, body, query):
    """Sets the name players see for a world ("X has joined <name>"): its DisplayName. The folder,
    and so warps, player saves and commands like `world load`, keep the folder name."""
    sd = core.server_dir()
    if not sd:
        raise ApiError(409, "Set the server folder first.")
    world = str(body.get("world") or "").strip()
    if not world or world not in {w["name"] for w in hytale.worlds(sd)}:
        raise ApiError(400, "That world was not found in universe/worlds.")
    name = " ".join(str(body.get("name") or "").split())   # no newlines, tabs or runs of spaces
    if len(name) > WORLD_NAME_MAX:
        raise ApiError(400, f"Keep the name to {WORLD_NAME_MAX} characters or fewer.")
    if name == world:
        name = ""
    core.settings.set_world_name(world, name)
    # The server rewrites world configs while it runs, so a running server gets it on its next start.
    pending = core.server.alive
    if not pending:
        hytale.apply_world_names(sd, {world: name})
    core.hub.publish("settings", core.settings.public())
    core.worldmap.refresh_worlds()
    return {"world": world, "name": name, "pending": pending}


@r.post("/api/world/time")
def world_time(core, body, query):
    _need_running(core)
    if body.get("pause"):
        core.server.send("time pause")
        return
    preset = str(body.get("preset") or "")
    if preset not in hytale.TIME_PRESETS:
        raise ValueError("Pick dawn, midday, dusk or midnight.")
    core.server.send(f"time set {preset}")


@r.post("/api/world/weather")
def world_weather(core, body, query):
    _need_running(core)
    wid = str(body.get("id") or "").strip()
    if not wid or wid == "reset":
        core.server.send("weather reset")
    elif hytale.ITEM_RE.match(wid):
        core.server.send(f"weather set {wid}")
    else:
        raise ValueError("That is not a valid weather id.")


@r.post("/api/world/save")
def world_save(core, body, query):
    _need_running(core)
    core.server.send("world save --all --confirm")


@r.get("/api/world/config")
def world_config(core, body, query):
    sd = core.server_dir()
    if not sd:
        raise ApiError(409, "Set the server folder first.")
    cfg = hytale.read_config(sd)
    keys = list(hytale.EDITABLE_CONFIG)
    out = {k: cfg.get(k) for k in keys}
    out["GameMode"] = (cfg.get("Defaults") or {}).get("GameMode")
    pending = core.settings.get("pending_config") or {}
    out.update(pending)
    worlds = hytale.worlds(sd)
    _sync_world_names(core, sd)
    names = core.settings.get("world_names") or {}
    for w in worlds:   # a name set while the server runs is written on its next start
        w["pending_name"] = w["name"] in names and names[w["name"]] != w["display_name"]
    return {"config": out, "exists": bool(cfg), "worlds": worlds, "running": core.server.alive,
            "pending": sorted(pending)}


@r.post("/api/world/config")
def world_config_save(core, body, query):
    sd = core.server_dir()
    if not sd:
        raise ApiError(409, "Set the server folder first.")
    changes = dict(body.get("changes") or {})
    live = []
    if core.server.running:
        # These two can change live; everything else is written now and used on the next start.
        if "MaxViewRadius" in changes:
            n = max(1, min(32, int(changes.pop("MaxViewRadius"))))
            core.server.send(f"maxviewradius {n}", source="orbisfox")
            core.watchdog.baseline_radius = core.watchdog.current_radius = n
            core.settings.update({"watchdog": {"baseline_radius": None}})
            live.append("view distance")
        if "MaxPlayers" in changes:
            n = max(1, min(1000, int(changes.pop("MaxPlayers"))))
            core.server.send(f"maxplayers --amount {n}", source="orbisfox")
            live.append("player limit")
    pending = []
    if changes and core.server.alive:
        # The server rewrites config.json while it runs, so these wait and are written just before
        # the next start.
        changes = hytale.config_changes(changes)
        core.settings.update({"pending_config": changes})
        pending = sorted(core.settings.get("pending_config") or {})
    elif changes:
        hytale.update_config(sd, changes)
        left = {k: v for k, v in (core.settings.get("pending_config") or {}).items() if k not in changes}
        core.settings.update({"pending_config": None})
        if left:
            core.settings.update({"pending_config": left})
    core.publish_server()
    return {"live": live, "pending": pending}


# ------------------------------------------------------------------------------- backups
@r.get("/api/backups")
def backups(core, body, query):
    return core.backups_info()


@r.post("/api/backups/create")
def backups_create(core, body, query):
    if core.backups.busy:
        raise ApiError(409, "A backup is already running.")
    if body.get("builtin"):
        _need_running(core)
        core.server.send("backup")
        return
    threading.Thread(target=core._bg_backup, args=("manual",), daemon=True).start()


@r.post("/api/backups/restore")
def backups_restore(core, body, query):
    name = str(body.get("name") or "")
    core.backups.path_of(name)
    if core.server.alive:
        raise ApiError(409, "Stop the server before restoring a backup.")

    def go():
        try:
            core.backups.restore(name)
            core.toast("Backup restored", name)
            if body.get("start"):
                core.server.start("after restoring a backup")
        except Exception as e:  # noqa: BLE001
            core.log_app(f"Restore failed: {e}", level="error")
            core.toast("Restore failed", str(e), "bad", 0)
    threading.Thread(target=go, daemon=True).start()


@r.post("/api/backups/delete")
def backups_delete(core, body, query):
    core.backups.delete(str(body.get("name") or ""))
    core.publish_backups()


@r.get("/api/backups/download")
def backups_download(core, body, query):
    name = _q(query, "name", "")
    return ("file", core.backups.path_of(name), name)


# ------------------------------------------------------------------------------- updates
@r.post("/api/updates/check")
def updates_check(core, body, query):
    return core.updates.check()


@r.post("/api/updates/install")
def updates_install(core, body, query):
    core.updates.install(body.get("method") or "auto", warn=body.get("warn", True) is not False)


@r.post("/api/updates/get-downloader")
def updates_get_downloader(core, body, query):
    return {"path": core.updates.fetch_downloader()}


# ------------------------------------------------------------------------------- performance
@r.get("/api/perf")
def perf(core, body, query):
    br = core.bridge.last if core.bridge.connected else None
    return {"watchdog": core.watchdog.info(), "tips": wdmod.recommend(core),
            "worlds": (br or {}).get("worlds") or [], "history": list(core.history),
            "system": {"cpus": os.cpu_count(), "mem_total": core.sampler.system_memory()[0]},
            "launch": core.server.launch_info}


@r.post("/api/perf/apply")
def perf_apply(core, body, query):
    tip = next((t for t in wdmod.recommend(core) if t["id"] == body.get("id")), None)
    if not tip:
        raise ValueError("That suggestion no longer applies.")
    if tip.get("apply"):
        core.settings.update(tip["apply"])
    if tip.get("apply_config"):
        world_config_save(core, {"changes": tip["apply_config"]}, {})
    core.hub.publish("settings", core.settings.public())
    return {"restart_needed": bool(tip.get("apply")) and core.server.alive}


# ------------------------------------------------------------------------------- map
@r.get("/api/map/chunks")
def map_chunks(core, body, query):
    """Chunks in memory right now (the 'Loaded chunks' overlay). Needs the OrbisFox Bridge plugin."""
    if not core.bridge.connected:
        raise ApiError(409, "The loaded-chunk overlay needs the OrbisFox Bridge plugin and a running server.")
    return core.bridge.chunks(_q(query, "world", ""))


@r.get("/api/map/info")
def map_info(core, body, query):
    return dict(core.worldmap.info(), page=f"/map/{core.panel.map_key()}/index.html")


@r.post("/api/map/new-link")
def map_new_link(core, body, query):
    """Makes links to the map on the panel's port stop working, such as one a removed device kept."""
    core.panel.map_key(new=True)


@r.get("/api/memories")
def memories(core, body, query):
    return core.memories.view()


@r.post("/api/bridge/install")
def bridge_install(core, body, query):
    core.bridge.install()
    core.publish_server()
    return {"restart_needed": core.server.alive}


@r.post("/api/chunks/unload")
def chunks_unload(core, body, query):
    _need_running(core)
    core.server.send("chunk unload")


# ------------------------------------------------------------------------------- files
@r.get("/api/logs")
def logs(core, body, query):
    sd = core.server_dir()
    return {"files": hytale.log_files(sd) if sd else []}


@r.get("/api/logs/read")
def logs_read(core, body, query):
    sd = core.server_dir()
    name = _q(query, "name", "")
    if not sd or not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError("Unknown log file.")
    p = os.path.join(sd, "logs", name)
    size = os.path.getsize(p)
    with open(p, "rb") as f:
        if size > 400_000:
            f.seek(size - 400_000)
        text = f.read().decode("utf-8", "replace")
    return {"name": name, "text": hytale.ANSI_RE.sub("", text), "truncated": size > 400_000}


@r.get("/api/mods")
def mods(core, body, query):
    sd = core.server_dir()
    return {"mods": hytale.mods(sd) if sd else [], "bridge": core.bridge.info()}


@r.post("/api/mods/toggle")
def mods_toggle(core, body, query):
    sd = core.server_dir()
    f = str(body.get("file") or "")
    if not sd or not f or "/" in f or "\\" in f or ".." in f:
        raise ValueError("Unknown mod file.")
    src = os.path.join(sd, "mods", f)
    if not os.path.isfile(src):
        raise FileNotFoundError(f)
    dst = src[: -len(".disabled")] if f.endswith(".disabled") else src + ".disabled"
    os.replace(src, dst)
    name = os.path.basename(dst)
    core.log_app(f"Mod {'switched off' if dst.endswith('.disabled') else 'switched on'} in the panel: "
                 f"{f} is now {name}.")
    return {"restart_needed": core.server.alive}


@r.post("/api/open")
def open_folder(core, body, query):
    if not _q(query, "_local"):
        raise ApiError(403, "Folders can only be opened on the server PC.")
    which = body.get("which")
    sd = core.server_dir()
    paths = {"server": sd, "logs": sd and os.path.join(sd, "logs"), "mods": sd and os.path.join(sd, "mods"),
             "backups": core.backups.dir, "data": core.data_dir, "map": core.worldmap.dir,
             "builtin-backups": sd and os.path.join(sd, core.settings["backups"].get("hytale_dir") or "backups")}
    if which not in paths:
        raise ValueError("Unknown folder.")
    core.open_path(paths[which])


@r.get("/api/fs/list")
def fs_list(core, body, query):
    _server_pc(query, "Browsing the server PC's folders")
    from . import fsbrowse
    return fsbrowse.listdir(_q(query, "path", ""))


@r.get("/api/fs/find")
def fs_find(core, body, query):
    _server_pc(query, "Browsing the server PC's folders")
    from . import fsbrowse
    return fsbrowse.find_servers()


# ------------------------------------------------------------------------------- settings
SETTINGS_KEYS = {"server_dir", "java", "bind", "ram_min_gb", "ram_max_gb", "aot_cache", "gc_log", "exit_on_oom",
                 "jvm_args", "server_args", "auto_start", "auto_restart", "stop_timeout_s", "backups", "restarts",
                 "watchdog", "updates", "panel", "plugin_port", "start_with_windows", "track_gpu", "veto", "map", "window", "app_updates",
                 "assets", "warn_sound"}


# What decides which programs run on the server PC, which files are served, or who gets in. Someone who
# only got hold of a signed-in device can't change these.
PROTECTED = {
    "server_dir": "the server folder", "java": "the Java path", "jvm_args": "the Java arguments",
    "server_args": "the server arguments", "assets": "the assets file", "panel.port": "the panel port",
    "panel.lan": "network access", "panel.trust_days": "how long devices stay trusted",
    "updates.downloader": "the downloader path", "app_updates.repo": "where OrbisFox updates come from",
    "backups.dir": "the backup folder", "backups.hytale_dir": "the server's backup folder", "map.dir": "the map folder",
}


def _protected_changes(settings, changes):
    out = []
    for path, label in PROTECTED.items():
        top, _, key = path.partition(".")
        if top not in changes:
            continue
        new, old = changes[top], settings.get(top)
        if key:
            if not isinstance(new, dict):
                raise ValueError(f"Bad value for {top}.")
            if key not in new:
                continue
            new, old = new[key], (old or {}).get(key)
        if new != old and (new or old):
            out.append(label)
    return out


@r.get("/api/settings")
def settings_get(core, body, query):
    from .jvm import find_java
    java, major = find_java(core.settings["java"])
    lay = hytale.locate(core.settings["server_dir"])
    return {"settings": core.settings.public(), "java": {"path": java, "version": major}, "layout": lay}


@r.post("/api/settings")
def settings_save(core, body, query):
    changes = {k: v for k, v in (body.get("changes") or {}).items() if k in SETTINGS_KEYS}
    if "panel" in changes:
        changes["panel"] = {k: v for k, v in changes["panel"].items() if k in ("port", "lan", "trust_days")}
        if "trust_days" in changes["panel"]:
            changes["panel"]["trust_days"] = max(1, min(365, int(changes["panel"]["trust_days"])))
        if changes["panel"].get("lan") and not core.settings["panel"].get("password_hash"):
            raise ApiError(400, "Set a panel password before allowing other devices.")
    for k in ("ram_min_gb", "ram_max_gb"):
        if k in changes:
            changes[k] = max(1.0, min(512.0, float(changes[k])))
    if "server_dir" in changes:
        lay = hytale.locate(changes["server_dir"])
        if lay["jar"]:
            changes["server_dir"] = lay["server_dir"]
    blocked = _protected_changes(core.settings, changes)
    if blocked:
        _server_pc(query, "Changing " + ", ".join(blocked))
    old_sw = core.settings["start_with_windows"]
    old_panel = {k: core.settings["panel"].get(k) for k in ("port", "lan")}
    old_dir = hytale.locate(core.settings["server_dir"])["server_dir"]
    core.settings.update(changes)
    if "start_with_windows" in changes and changes["start_with_windows"] != old_sw:
        from . import desktop
        desktop.set_startup(bool(changes["start_with_windows"]))
    imported = []
    if "map" in changes:
        core.worldmap.start_share()
    new_dir = changes.get("server_dir")
    if new_dir and hytale.locate(new_dir)["jar"] and os.path.normcase(new_dir) != os.path.normcase(old_dir or ""):
        imported = core.import_server(changes["server_dir"])
    core.hub.publish("settings", core.settings.public())
    core.publish_server()
    restart_panel = any(core.settings["panel"].get(k) != v for k, v in old_panel.items())
    return {"settings": core.settings.public(), "panel_restart_needed": restart_panel, "imported": imported}


@r.post("/api/settings/import")
def settings_import(core, body, query):
    _server_pc(query, "Importing the server's start script")
    sd = core.server_dir()
    if not sd:
        raise ApiError(409, "Set the server folder first.")
    return {"imported": core.import_server(sd)}


@r.post("/api/settings/password")
def settings_password(core, body, query):
    """Changing the password takes the current one. Forgot it? `--set-password` on the server PC."""
    if core.settings["panel"].get("password_hash"):
        core.panel.check_password("the trusted device " + _q(query, "_session")["name"], body.get("current"))
    else:
        _server_pc(query, "Setting the first panel password")
    core.panel.set_password(str(body.get("password") or ""))
    return {"ok": True}


# ------------------------------------------------------------------------------- trusted devices
@r.get("/api/session")
def session_get(core, body, query):
    s = _q(query, "_session")
    return {k: v for k, v in s.items() if k != "token"}


@r.post("/api/unlock")
def session_unlock(core, body, query):
    core.devices.unlock(_q(query, "_session")["token"], body.get("code"))


@r.get("/api/devices")
def devices_list(core, body, query):
    return core.devices.list(codes=bool(_q(query, "_local")), current=_q(query, "_session")["id"])


@r.post("/api/devices/revoke")
def devices_revoke(core, body, query):
    return {"name": core.devices.revoke(body.get("id"))}


@r.post("/api/app/check-update")
def app_check_update(core, body, query):
    return core.appupdates.check()


@r.post("/api/app/update")
def app_update(core, body, query):
    core.appupdates.install(warn=body.get("warn", True) is not False)


_other_data = {"t": 0, "found": []}


@r.get("/api/app/other-data")
def app_other_data(core, body, query):
    """Settings left in other copies of OrbisFox on this PC (for restoring them)."""
    from . import storage
    if time.time() - _other_data["t"] > 30:
        _other_data.update(t=time.time(), found=storage.find_other_data(core.data_dir))
    return {"found": _other_data["found"], "data_dir": core.data_dir}


@r.post("/api/app/adopt-data")
def app_adopt_data(core, body, query):
    _server_pc(query, "Restoring another copy's settings")
    from . import storage
    from .selfupdate import relaunch
    path = str(body.get("path") or "")
    if not any(os.path.normcase(f["path"]) == os.path.normcase(path) for f in _other_data["found"]):
        raise ValueError("Look for other copies first, then pick one of them.")
    if core.server.alive:
        raise ApiError(409, "Stop the server first: OrbisFox restarts to load those settings.")
    keep = storage.adopt(path, core.data_dir)
    core.log_app(f"Restored settings from {path}. What was here before is kept in {keep}.")
    threading.Thread(target=lambda: (time.sleep(0.5), relaunch(core, message="Restarting with the restored settings.")),
                     daemon=True).start()
    return {"restarting": True, "kept": keep}


@r.post("/api/app/install-copy")
def app_install_copy(core, body, query):
    """Copies a temporary OrbisFox (started from inside a ZIP) to a lasting folder and restarts it there."""
    from . import desktop, storage
    from .selfupdate import relaunch
    if core.server.alive:
        raise ApiError(409, "Stop the server first: OrbisFox restarts from its new folder.")
    dest = storage.install_copy(storage.standard_install_dir())
    desktop.make_shortcuts(dest)
    if core.settings.get("start_with_windows"):
        desktop.set_startup(True, dest)
    storage.register(core.data_dir, __version__, dest)
    core.log_app(f"Installed OrbisFox in {dest} and pointed the shortcuts there.")
    threading.Thread(target=lambda: (time.sleep(0.5), relaunch(core, app_dir=dest, message="Restarting from the installed copy.")),
                     daemon=True).start()
    return {"restarting": True, "dir": dest}


@r.post("/api/app/quit")
def app_quit(core, body, query):
    def go():
        time.sleep(0.5)
        core.shutdown()
        os._exit(0)
    threading.Thread(target=go, daemon=True).start()


router = r
