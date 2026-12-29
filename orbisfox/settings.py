"""OrbisFox's own settings (not the Hytale server's config.json), kept in <data>/settings.json.
The data folder is per user (see storage.py), so every copy of OrbisFox shares it."""
import copy
import os
import re
import threading

from . import storage

APP_DIR = storage.APP_DIR
DATA_DIR = os.environ.get("ORBISFOX_DATA") or storage.default_data_dir()

DEFAULTS = {
    # --- the Hytale server -------------------------------------------------------------------
    "server_dir": "",          # folder holding HytaleServer.jar (the "Server" folder of the download)
    "java": "",                # blank = find Java 25 automatically
    "jar": "HytaleServer.jar",
    "assets": "",              # blank = Assets.zip next to the jar or one folder up
    "bind": "0.0.0.0:5520",
    "ram_min_gb": 2,
    "ram_max_gb": 6,
    "aot_cache": True,         # -XX:AOTCache=HytaleServer.aot when the file exists (faster boot)
    "gc_log": True,            # lets OrbisFox watch memory pressure (see docs/chunk-freeze.md)
    "exit_on_oom": True,       # a server that runs out of memory exits (and is restarted) instead of hanging
    "jvm_args": "",
    "server_args": "",
    "auto_start": False,       # start the server when OrbisFox opens
    "auto_restart": True,      # restart after a crash
    "stop_timeout_s": 90,
    # --- backups -----------------------------------------------------------------------------
    "backups": {
        "dir": "",             # blank = <data folder>/backups
        "keep": 20,
        "every_minutes": 0,    # 0 = only on demand / before updates
        "before_update": True,
        "include_mods": True,
        "hytale_builtin": True,    # also let the server make its own backups (--backup)
        "hytale_dir": "backups",   # relative to the Server folder, like the official scripts
        "hytale_frequency": 30,    # minutes
    },
    # --- scheduled restarts ------------------------------------------------------------------
    "restarts": {
        "daily": [],           # e.g. ["05:00"]
        "warn_minutes": [10, 5, 1],
        "message": "Server restarting in {time}.",
    },
    # --- watchdog (the "too many chunks" freeze) -----------------------------------------------
    "watchdog": {
        "enabled": True,
        "heap_percent": 92,            # live heap after a full GC above this ...
        "gc_overhead_percent": 40,     # ... or this share of wall time spent paused in GC
        "window_s": 120,               # ... sustained for this long
        "unresponsive_s": 90,          # console stops answering for this long
        "action": "restart",           # "restart" | "warn"
        "warn_players": True,
        "warn_seconds": 60,            # countdown before a recovery restart (operators can /veto)
        "adaptive_view": True,         # lower the view radius live while memory is tight
        "try_chunk_unload": True,      # send `chunk unload` once before a recovery restart
        "baseline_radius": None,       # the configured radius while OrbisFox has it lowered
    },
    # --- updates -----------------------------------------------------------------------------
    "updates": {
        "downloader": "",      # path to hytale-downloader(.exe); blank = look in server_dir/..
        "patchline": "release",
        "check_every_hours": 6,
        "auto_install": "off",  # "off" | "empty" (when nobody is online) | "always" (warn, operators can veto)
        "manage_server_updates": True,   # switch off the server's own AutoApplyMode; OrbisFox does it
    },
    # --- a sound with restart and shutdown warnings (played by the OrbisFox Bridge plugin) ----------
    "warn_sound": {
        "enabled": True,           # when a countdown starts, and again at 30 and 10 seconds
        "sound": "SFX_Sleep_Notification",   # a Hytale sound event ID
        "volume": 1.0,             # 0 to 2
    },
    # --- in-game operators can cancel automated restarts and updates -------------------------------
    "veto": {
        "enabled": True,
        "cooldown_minutes": 5,     # after a veto, nothing of that kind starts for this long (recovery restarts then retry)
        "command": "veto",
    },
    # --- the OrbisFox panel itself ------------------------------------------------------------
    "panel": {
        "port": 8765,
        "lan": False,          # allow other devices to open the panel (needs a password)
        "trust_days": 30,      # how long a trusted device goes without entering the password again
        "map_key": "",         # part of the map link on the panel's port (made on first start)
        "password_hash": "",
        "salt": "",
    },
    "start_with_windows": False,
    "window": "app",           # "app" (chromeless window), "browser" (normal tab) or "none"
    "track_gpu": False,        # GPU counters cost a little CPU; the server itself doesn't render
    # --- explored-world map (tiles come from the OrbisFox Bridge plugin) -------------------------------
    "map": {
        "dir": "",                 # blank = <OrbisFox data>/map
        "public": False,           # share it read-only on your network (for OBS, another PC, a phone)
        "port": 8767,
        "key": "",                 # optional: viewers need ?key=... in the link
        "show_players": True,      # player markers on the map
        "show_memories": True,     # the Memories page next to the map
        "show_memory_carriers": True,   # who is carrying which memory
        "backfill": False,         # fill in old areas slowly while nobody is online (the server loads them)
    },
    # --- OrbisFox updating itself from GitHub ------------------------------------------------------
    "app_updates": {
        "check_every_hours": 6,
        "auto": "off",             # "off" (ask in the panel) or "empty" (install when nobody is online)
        "repo": "AlphaFoxtrot0/orbisfox",
    },
    "plugin_port": 8766,       # where the OrbisFox companion plugin reports (localhost only)
    "player_names": {},        # uuid -> last known name (filled in as players are seen)
    "world_names": {},         # world folder name -> in-game name (its DisplayName; "" = use the folder name)
}


def _merge(base, extra):
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


class Settings:
    def __init__(self, path=None):
        self.path = path or os.path.join(DATA_DIR, "settings.json")
        self._lock = threading.RLock()
        self.data = copy.deepcopy(DEFAULTS)
        self.load_problem = None     # shown in the panel; the unreadable file was kept aside
        self.recovered = []
        try:
            saved = storage.read_json(self.path, None, log=self.recovered.append)
        except storage.Unreadable as e:
            saved, self.load_problem = None, str(e)
        if isinstance(saved, dict):
            _merge(self.data, saved)
        if os.name != "nt":
            self._drop_windows_paths()

    def _drop_windows_paths(self):
        """Settings brought over from a Windows PC: C:\\ paths mean nothing here, and a backup folder
        named "D:\\Backups" would even be created. Back to the defaults, and say so."""
        gone = []
        for path in ("server_dir", "java", "assets", "backups.dir", "map.dir", "updates.downloader", "remote.cloudflared"):
            *parts, key = path.split(".")
            d = self.data
            for p in parts:
                d = d.get(p) if isinstance(d, dict) else None
            if isinstance(d, dict) and re.match(r"[A-Za-z]:[\\/]|\\\\", str(d.get(key) or "")):
                gone.append(d[key])
                d[key] = ""
        if gone:
            self.recovered.append("These settings came from a Windows PC, so these paths were cleared; set the ones you need "
                                  "again in Settings: " + ", ".join(gone))

    def __getitem__(self, key):
        with self._lock:
            return self.data[key]

    def get(self, key, default=None):
        with self._lock:
            return self.data.get(key, default)

    def update(self, changes):
        with self._lock:
            _merge(self.data, changes)
            self.save()

    def set_world_name(self, world, name):
        """Sets a world's in-game name. "" means "use the folder name" and is kept (not removed), so
        an old DisplayName still on disk isn't adopted back before the server restarts."""
        with self._lock:
            self.data.setdefault("world_names", {})[world] = name or ""
            self.save()

    def adopt_world_names(self, on_disk):
        """Worlds OrbisFox hasn't named yet take the DisplayName the server already has."""
        with self._lock:
            names = self.data.setdefault("world_names", {})
            new = {k: v for k, v in on_disk.items() if k not in names and v}
            if new:
                names.update(new)
                self.save()
            return bool(new)

    def save(self):
        with self._lock:
            storage.write_json(self.path, self.data, backup=True, indent=2)

    def public(self):
        """Settings as sent to the panel: never the password hash."""
        with self._lock:
            d = copy.deepcopy(self.data)
        d["panel"].pop("password_hash", None)
        d["panel"].pop("salt", None)
        d["panel"]["has_password"] = bool(self.data["panel"].get("password_hash"))
        if isinstance(d.get("remote"), dict):   # Cloudflare tokens never leave this PC
            d["remote"].pop("api_token", None)
            d["remote"].pop("tunnel_token", None)
        return d
