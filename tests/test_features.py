"""Tests for importing an existing server, Memories, operator vetoes, the folder browser and self-update.

python -m unittest
"""
import json
import os
import shutil
import tempfile
import threading
import time
import types
import unittest
import zipfile
from unittest import mock

from orbisfox import __version__, demo, fsbrowse, importer, selfupdate
from orbisfox.memories import Memories, build_catalog
from orbisfox.settings import Settings
from orbisfox.veto import Vetoes


def make_server(tmp, script=None, jvm_options=None, config=None):
    game = os.path.join(tmp, "game")
    sd = os.path.join(game, "Server")
    os.makedirs(sd)
    with zipfile.ZipFile(os.path.join(sd, "HytaleServer.jar"), "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Implementation-Version: 0.7.7\n")
    with zipfile.ZipFile(os.path.join(game, "Assets.zip"), "w") as z:
        z.writestr("x", "y")
    if script:
        with open(os.path.join(game, "start.bat"), "w") as f:
            f.write(script)
    if jvm_options:
        with open(os.path.join(game, "jvm.options"), "w") as f:
            f.write(jvm_options)
    if config is not None:
        with open(os.path.join(sd, "config.json"), "w") as f:
            json.dump(config, f)
    return sd


OFFICIAL = """@echo off
if exist ..\\jvm.options set JVM_OPTS=@..\\jvm.options
cd Server
set DEFAULT_ARGS=--assets ../Assets.zip --backup --backup-dir backups --backup-frequency 30
java %JVM_OPTS% -XX:AOTCache=HytaleServer.aot -jar HytaleServer.jar %DEFAULT_ARGS% %*
"""


class ImportExisting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_official_layout_with_jvm_options(self):
        sd = make_server(self.tmp, OFFICIAL, "# memory\n-Xms2G\n-Xmx8G\n-XX:+UseZGC\n",
                         {"MaxViewRadius": 12, "Update": {"Patchline": "pre-release", "AutoApplyMode": "WhenEmpty"}})
        ch, notes = importer.analyse(sd)
        self.assertEqual(ch["ram_max_gb"], 8)
        self.assertEqual(ch["ram_min_gb"], 2)
        self.assertTrue(ch["aot_cache"])
        self.assertEqual(ch["backups"], {"hytale_builtin": True, "hytale_dir": "backups", "hytale_frequency": 30})
        self.assertEqual(ch["updates"], {"patchline": "pre-release", "auto_install": "empty"})
        self.assertEqual(ch["server_args"], "")
        self.assertTrue(notes)

    def test_custom_script_flags(self):
        script = ('@echo off\ncd Server\n"C:\\Java\\bin\\java.exe" -Xmx6G -Xms6G -XX:+UseG1GC -Dfoo=bar '
                  '-jar HytaleServer.jar --assets ../Assets.zip --bind 0.0.0.0:5521 --auth-mode offline --disable-sentry\n')
        sd = make_server(self.tmp, script, config={})
        ch, _ = importer.analyse(sd)
        self.assertEqual(ch["ram_max_gb"], 6)
        self.assertEqual(ch["bind"], "0.0.0.0:5521")
        self.assertIn("-XX:+UseG1GC", ch["jvm_args"])
        self.assertIn("-Dfoo=bar", ch["jvm_args"])
        self.assertEqual(ch["server_args"], "--auth-mode offline --disable-sentry")
        self.assertFalse(ch["backups"]["hytale_builtin"])

    def test_config_backup_block(self):
        sd = make_server(self.tmp, config={"Backup": {"Enabled": True, "FrequencyMinutes": 15, "Directory": "bk"}})
        ch, _ = importer.analyse(sd)
        self.assertEqual(ch["backups"], {"hytale_builtin": True, "hytale_frequency": 15, "hytale_dir": "bk"})


class MemoriesFromFiles(unittest.TestCase):
    def test_catalog_and_status(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        sd = make_server(tmp, config={})
        assets = os.path.join(tmp, "game", "Assets.zip")
        demo.write_assets(assets)
        cat = build_catalog(assets)
        ids = {e["id"]: e for e in cat["entries"]}
        self.assertEqual(len(ids), len(demo.CREATURES))
        self.assertEqual(ids["Bat"]["where"], [{"zone": "Emerald Wilds", "biomes": ["Caves (Goblins)"]}])
        self.assertEqual(ids["Yeti"]["time"], "night")
        self.assertEqual(ids["Trork_Warrior"]["unlock"], "Kill")
        self.assertTrue(ids["Skeleton_Soldier"]["placed"])
        # restored + carried from the save files
        os.makedirs(os.path.join(sd, "universe", "resources"))
        os.makedirs(os.path.join(sd, "universe", "players"))
        with open(os.path.join(sd, "universe", "resources", "Memories.json"), "w") as f:
            json.dump({"Memories": [{"Id": "NPC", "NPCRole": "Boar"}]}, f)
        with open(os.path.join(sd, "universe", "players", "0a1b2c3d-1111-2222-3333-444455556666.json"), "w") as f:
            json.dump({"Components": {"Nameplate": {"Text": "Kit"}, "PlayerMemories": {"Memories": [
                {"Id": "NPC", "NPCRole": "Yeti", "FoundLocationNameKey": "server.map.region.Zone3_Tier1"}]}}}, f)
        s = Settings(os.path.join(tmp, "s.json"))
        s.update({"server_dir": sd})
        core = types.SimpleNamespace(settings=s, data_dir=tmp, server_dir=lambda: sd,
                                     players=types.SimpleNamespace(names=lambda: {}),
                                     log_app=lambda *a, **k: None, hub=types.SimpleNamespace(publish=lambda *a: None))
        m = Memories(core)
        m.catalog(wait=True)
        v = m.view()
        self.assertTrue(v["ready"])
        st = {e["id"]: e for e in v["entries"]}
        self.assertEqual(st["Boar"]["status"], "restored")
        self.assertEqual(st["Yeti"]["status"], "carried")
        self.assertEqual(st["Yeti"]["carried_by"][0]["where"], "Frostmarch Tundra")
        self.assertEqual(v["totals"]["missing"], len(demo.CREATURES) - 2)


class Vetoing(unittest.TestCase):
    def make(self, online=True):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        s = Settings(os.path.join(tmp, "s.json"))
        sent = []
        core = types.SimpleNamespace(
            settings=s, players=types.SimpleNamespace(online={"u": {}} if online else {}),
            bridge=types.SimpleNamespace(notify_ops=lambda t: sent.append(t) or 1, connected=True),
            publish_server=lambda: None, log_app=lambda *a, **k: None, toast=lambda *a, **k: None,
            server=types.SimpleNamespace(running=False), on_vetoed=lambda k, l: sent.append(("vetoed", k)),
            is_op=lambda name: name.lower() == "feran_fox")
        return Vetoes(core), sent

    def test_veto_cancels_and_cools_down(self):
        v, sent = self.make()
        cancelled = threading.Event()
        ev = v.begin("watchdog", 60, cancel=cancelled.set)
        self.assertIn("/veto", sent[0])
        self.assertTrue(v.check_line("Feran_Fox executed command: veto"))
        self.assertTrue(ev.is_set() and cancelled.is_set())
        self.assertGreater(v.blocked("watchdog"), 290)
        self.assertEqual(v.blocked("daily"), 0)
        self.assertIn(("vetoed", "watchdog"), sent)
        # the plugin's own report of the same veto is ignored
        self.assertFalse(v.on_veto("Feran_Fox"))

    def test_no_prompt_when_nobody_online(self):
        v, sent = self.make(online=False)
        v.begin("daily", 600, cancel=lambda: None)
        self.assertEqual(sent, [])
        self.assertIsNone(v.active)

    def test_only_operators_can_veto(self):
        v, sent = self.make()
        ev = v.begin("daily", 300, cancel=lambda: None)
        self.assertTrue(v.check_line("Kweebec_Kid executed command: veto"))   # handled, but ignored
        self.assertFalse(ev.is_set())
        self.assertEqual(v.blocked("daily"), 0)
        self.assertTrue(v.check_line("Feran_Fox executed command: veto"))
        self.assertTrue(ev.is_set())

    def test_operator_groups_with_every_permission(self):
        from orbisfox import hytale
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        perms = {"users": {"u1": {"groups": ["Moderators"]}, "u2": {"groups": ["op"]}, "u3": {"groups": ["Default"]},
                           "u4": {"groups": ["hytale:Admin"]}},
                 "groups": {"Default": [], "Moderators": {"permissions": ["*"]}, "Builders": ["build.*"]}}
        with open(os.path.join(tmp, "permissions.json"), "w") as f:
            json.dump(perms, f)
        ops = {o["uuid"] for o in hytale.read_access(tmp, {})["ops"]}
        self.assertEqual(ops, {"u1", "u2", "u4"})

    def test_console_is_not_an_operator_veto(self):
        v, _ = self.make()
        v.begin("update", 300, cancel=lambda: None)
        self.assertFalse(v.check_line("Console executed command: veto"))
        self.assertIsNotNone(v.active)


class VetoedActionsStayCancelled(unittest.TestCase):
    """A veto cancels the restart or update; it doesn't just put it off for the cool-down."""

    def test_daily_restart_is_skipped_not_retried(self):
        import datetime as dt
        from orbisfox.core import Core
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        s = Settings(os.path.join(tmp, "s.json"))
        soon = (dt.datetime.now() + dt.timedelta(minutes=3)).strftime("%H:%M")
        s.update({"restarts": {"daily": [soon], "warn_minutes": [5, 1]}})
        calls, cooldown = [], {"daily": 0}
        core = types.SimpleNamespace(settings=s, _schedule_done=set(),
                                     vetoes=types.SimpleNamespace(blocked=lambda k: cooldown.get(k, 0)))
        core.server = types.SimpleNamespace(running=True, pending=None,
                                            schedule=lambda *a, **k: calls.append((a, k)) or True)
        Core._daily_restarts(core)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["kind"], "daily")
        # An operator vetoes it; the countdown is gone. Later, even after the cool-down, nothing comes back.
        Core.on_vetoed(core, "daily", "daily restart")
        for left in (300, 0):
            cooldown["daily"] = left
            Core._daily_restarts(core)
        self.assertEqual(len(calls), 1)

    def test_vetoed_update_waits_until_nobody_is_online(self):
        from orbisfox.core import Core
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        s = Settings(os.path.join(tmp, "s.json"))
        s.update({"updates": {"auto_install": "always", "check_every_hours": 6}})
        installs, online = [], {"u": {}}
        core = types.SimpleNamespace(settings=s, update_vetoed=None, log_app=lambda *a, **k: None,
                                     toast=lambda *a, **k: None, server=types.SimpleNamespace(running=True),
                                     players=types.SimpleNamespace(online=online),
                                     vetoes=types.SimpleNamespace(blocked=lambda k: 0))
        core.updates = types.SimpleNamespace(checked_at=time.time(), busy=False, latest={"version": "0.8.1"},
                                             available=lambda: True, installed_version=lambda: "0.8.0",
                                             install=lambda *a, **k: installs.append((a, k)))
        Core.on_vetoed(core, "update", "update install")
        self.assertEqual(core.update_vetoed, "0.8.1")
        Core._periodic_update_check(core)
        self.assertEqual(installs, [])            # players still on: no second 5-minute warning
        online.clear()
        Core._periodic_update_check(core)
        self.assertEqual(installs[-1][1].get("warn"), False)   # everyone left: installs quietly
        # A newer version gets its own chance (operators can veto that one too).
        installs.clear()
        online["u"] = {}
        core.updates.latest = {"version": "0.8.2"}
        Core._periodic_update_check(core)
        self.assertEqual(installs[-1][1].get("automated"), True)

    def test_veto_message_says_what_happens_next(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        said = []
        core = types.SimpleNamespace(
            settings=Settings(os.path.join(tmp, "s.json")), players=types.SimpleNamespace(online={"u": {}}),
            bridge=types.SimpleNamespace(notify_ops=lambda t: 1, connected=True), publish_server=lambda: None,
            log_app=lambda m, **k: said.append(m), toast=lambda *a, **k: None,
            server=types.SimpleNamespace(running=False), on_vetoed=lambda k, l: None, is_op=lambda n: True)
        v = Vetoes(core)
        v.begin("daily", 300, cancel=lambda: None)
        v.on_veto("Feran_Fox")
        self.assertIn("next scheduled time", said[-1])
        self.assertNotIn("try again", said[-1])


class PanelCountdownVeto(unittest.TestCase):
    """A restart started from the panel with a warning ("Restart in 1 minute") can be vetoed in game,
    and the veto really stops the countdown: the server is not restarted."""

    def make(self):
        from orbisfox.server import Supervisor
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        stops, ops_msgs, chat = [], [], []

        class FakeServer(Supervisor):
            running = True
            alive = True

            def stop(self, reason="manual", restart=False):
                self.cancel_pending(quiet=True)
                stops.append((reason, restart))

            def warn_players(self, text, notice=True, level="warning"):
                chat.append(text)

        core = types.SimpleNamespace(
            settings=Settings(os.path.join(tmp, "s.json")), players=types.SimpleNamespace(online={"u": {}}),
            bridge=types.SimpleNamespace(notify_ops=lambda t: ops_msgs.append(t) or 1, connected=True),
            publish_server=lambda: None, log_app=lambda *a, **k: None, toast=lambda *a, **k: None,
            is_op=lambda n: n.lower() == "feran_fox", orphan=False)
        core.on_vetoed = lambda k, l: None
        core.vetoes = Vetoes(core)
        core.server = FakeServer(core)
        return core, stops, ops_msgs, chat

    def test_veto_cancels_a_panel_restart(self):
        from orbisfox import routes
        core, stops, ops_msgs, chat = self.make()
        routes.server_restart(core, {"warn_seconds": 2}, {})
        self.assertEqual(core.server.pending["kind"], "panel")
        self.assertTrue(core.server.pending["vetoable"])
        self.assertIn("/veto", ops_msgs[0])
        self.assertTrue(core.vetoes.check_line("Feran_Fox executed command: veto"))
        self.assertIsNone(core.server.pending)
        time.sleep(2.5)                               # past the time the restart would have happened
        self.assertEqual(stops, [])
        self.assertIn("Feran_Fox cancelled the restart.", chat[-1])
        # no cool-down: the owner can start it again straight away
        self.assertEqual(core.vetoes.blocked("panel"), 0)
        self.assertTrue(core.server.schedule("restart", 60, "restarted from the panel", kind="panel"))
        core.server.cancel_pending(quiet=True)

    def test_veto_with_nothing_pending_says_so(self):
        core, stops, ops_msgs, chat = self.make()
        self.assertFalse(core.vetoes.on_veto("Feran_Fox"))
        self.assertIn("nothing to cancel", ops_msgs[-1])

    def test_panel_restart_without_veto_still_happens(self):
        from orbisfox import routes
        core, stops, _, _ = self.make()
        routes.server_restart(core, {"warn_seconds": 1}, {})
        time.sleep(1.8)
        self.assertEqual(stops, [("restarted from the panel", True)])


class WarningSounds(unittest.TestCase):
    """A restart or shutdown countdown plays the warning sound with its first warning and again at
    30 and 10 seconds, unless it is switched off in Settings."""

    def run_countdown(self, seconds, enabled=True):
        from orbisfox import server as srv
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        clock = [1000.0]
        played, chat = [], []

        class FakeServer(srv.Supervisor):
            running = True
            alive = True

            def stop(self, reason="manual", restart=False):
                pass

            def warn_players(self, text, notice=True, level="warning"):
                chat.append((clock[0], text))

        class Tick:                                   # a cancel event whose wait moves the fake clock
            def is_set(self):
                return False

            def wait(self, t):
                clock[0] += t

        settings = Settings(os.path.join(tmp, "s.json"))
        settings.update({"warn_sound": {"enabled": enabled, "sound": "SFX_Sleep_Notification", "volume": 1.0}})
        core = types.SimpleNamespace(
            settings=settings, players=types.SimpleNamespace(online={"u": {}}),
            bridge=types.SimpleNamespace(connected=True, play_sound=lambda s, v: played.append((clock[0], s, v)) or 1),
            publish_server=lambda: None, log_app=lambda *a, **k: None)
        sv = FakeServer(core)
        real_time, real_threading = srv.time, srv.threading
        srv.time = types.SimpleNamespace(time=lambda: clock[0], sleep=lambda t: None)
        srv.threading = types.SimpleNamespace(
            Thread=lambda target, args=(), **k: types.SimpleNamespace(start=lambda: target(*args)),
            Event=real_threading.Event, Lock=real_threading.Lock, RLock=real_threading.RLock)
        try:
            sv._countdown("restart", clock[0] + seconds, "test", "Server restarting in {time}.", Tick())
        finally:
            srv.time, srv.threading = real_time, real_threading
        start = 1000.0 + seconds
        return [round(start - t) for t, _, _ in played], played, chat

    def test_sound_at_start_30_and_10_seconds(self):
        lefts, played, chat = self.run_countdown(60)
        self.assertEqual(lefts, [60, 30, 10])
        self.assertTrue(all(s == "SFX_Sleep_Notification" and v == 1.0 for _, s, v in played))
        self.assertGreater(len(chat), 3)              # 5, 4, 3, 2, 1 still only chat

    def test_long_countdown_starts_with_a_sound(self):
        lefts, _, _ = self.run_countdown(600)
        self.assertEqual(lefts, [600, 30, 10])

    def test_short_countdown_sounds_once_per_mark(self):
        lefts, _, _ = self.run_countdown(10)
        self.assertEqual(lefts, [10])

    def test_switched_off(self):
        lefts, _, chat = self.run_countdown(60, enabled=False)
        self.assertEqual(lefts, [])
        self.assertTrue(chat)


class FolderBrowser(unittest.TestCase):
    def test_lists_folders_and_spots_servers(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        sd = make_server(tmp)
        os.makedirs(os.path.join(tmp, "Backups"))
        d = fsbrowse.listdir(f'"{tmp}"')          # pasted with quotes
        names = {f["name"]: f for f in d["folders"]}
        self.assertTrue(names["game"]["server"])   # game/Server/HytaleServer.jar
        self.assertEqual(names["game"]["version"], "0.7.7")
        self.assertFalse(names["Backups"]["server"])
        self.assertEqual(fsbrowse.listdir(sd)["server"]["server_dir"], sd)
        self.assertEqual(fsbrowse.listdir(os.path.join(sd, "HytaleServer.jar"))["path"], sd)
        with self.assertRaises(FileNotFoundError):
            fsbrowse.listdir(os.path.join(tmp, "nope"))

    def test_only_the_server_pc_may_browse(self):
        from orbisfox import routes
        from orbisfox.httpd import ApiError
        for path in ("/api/fs/list", "/api/fs/find"):
            fn = routes.r.routes[("GET", path)]
            with self.assertRaises(ApiError) as e:
                fn(None, {}, {"_local": [""], "path": [""]})
            self.assertEqual(e.exception.status, 403)
        d = routes.r.routes[("GET", "/api/fs/list")](None, {}, {"_local": ["1"], "path": [""]})
        self.assertIn("places", d)


class SelfUpdate(unittest.TestCase):
    def make(self, fetched):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        events = []
        core = types.SimpleNamespace(
            settings=Settings(os.path.join(tmp, "data", "s.json")), data_dir=os.path.join(tmp, "data"),
            log_app=lambda *a, **k: None, toast=lambda *a, **k: events.append(a[0]),
            hub=types.SimpleNamespace(publish=lambda k, d: None))
        os.makedirs(core.data_dir)
        real = selfupdate.net.fetch
        selfupdate.net.fetch = lambda url, timeout=15: fetched(url)
        self.addCleanup(setattr, selfupdate.net, "fetch", real)
        return selfupdate.AppUpdates(core), core, tmp, events

    def test_a_service_leaves_the_restart_to_systemd(self):
        did = []
        core = types.SimpleNamespace(players=types.SimpleNamespace(save=lambda force: did.append("saved")),
                                     remote=types.SimpleNamespace(stop=lambda: did.append("tunnel")), log_app=lambda m: None)
        with mock.patch.dict(os.environ, ORBISFOX_SERVICE="1"), mock.patch("os._exit", side_effect=SystemExit) as left, \
                mock.patch.object(selfupdate.subprocess, "Popen") as started, self.assertRaises(SystemExit):
            selfupdate.relaunch(core)
        left.assert_called_once_with(selfupdate.RESTART_EXIT)
        started.assert_not_called()
        self.assertEqual(did, ["saved", "tunnel"])
        with open(os.path.join(selfupdate.APP_DIR, "packaging", "orbisfox.service")) as f:
            self.assertIn(f"RestartForceExitStatus={selfupdate.RESTART_EXIT}\n", f.read())

    def test_newer_version_on_main_is_offered_once(self):
        up, _, _, events = self.make(lambda url: b"99.0.0\r\n")
        info = up.check()
        self.assertTrue(info["available"])
        self.assertEqual(info["latest"], "99.0.0")
        self.assertEqual(info["current"], __version__)
        up.check()
        self.assertEqual(len(events), 1)

    def test_same_version_or_junk_is_not_an_update(self):
        up, *_ = self.make(lambda url: __version__.encode())
        self.assertFalse(up.check()["available"])
        up, *_ = self.make(lambda url: b"<html>404</html>")
        info = up.check()
        self.assertFalse(info["available"])
        self.assertIn("Could not check", info["error"])

    def test_replacing_files_keeps_the_data_folder(self):
        up, core, tmp, _ = self.make(lambda url: b"99.0.0")
        app = os.path.join(tmp, "app")
        os.makedirs(os.path.join(app, "orbisfox"))
        os.makedirs(os.path.join(app, "data"))
        for rel, text in (("orbisfox/__init__.py", "old"), ("README.md", "old"), ("data/settings.json", "mine")):
            with open(os.path.join(app, rel), "w") as f:
                f.write(text)
        src = os.path.join(tmp, "release.zip")
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("orbisfox-99.0.0/orbisfox/__init__.py", "new")
            z.writestr("orbisfox-99.0.0/README.md", "new")
            z.writestr("orbisfox-99.0.0/web/new.js", "new")
            z.writestr("orbisfox-99.0.0/data/settings.json", "theirs")
            z.writestr("../evil.txt", "nope")
        real_dl, real_app = selfupdate.net.download, selfupdate.APP_DIR
        selfupdate.net.download = lambda url, dest, **k: shutil.copy(src, dest)
        selfupdate.APP_DIR = app
        self.addCleanup(setattr, selfupdate.net, "download", real_dl)
        self.addCleanup(setattr, selfupdate, "APP_DIR", real_app)
        up.check()
        up._replace_files()

        def read(rel):
            with open(os.path.join(app, rel)) as f:
                return f.read()
        self.assertEqual(read("orbisfox/__init__.py"), "new")
        self.assertEqual(read("README.md"), "new")
        self.assertEqual(read("web/new.js"), "new")
        self.assertEqual(read("data/settings.json"), "mine")
        self.assertFalse(os.path.exists(os.path.join(tmp, "evil.txt")))
        self.assertFalse(os.path.exists(os.path.join(core.data_dir, "update")))


if __name__ == "__main__":
    unittest.main()


class WorldNames(unittest.TestCase):
    """World names become the world's DisplayName ("X has joined <name>"); the folder never moves."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        from orbisfox.worldmap import WorldMap
        self.published = []
        self.sd = os.path.join(self.tmp, "Server")
        self.wcfg = os.path.join(self.sd, "universe", "worlds", "default", "config.json")
        os.makedirs(os.path.dirname(self.wcfg))
        with open(self.wcfg, "w") as f:
            json.dump({"Version": 4, "Seed": 7}, f)
        self.server = types.SimpleNamespace(alive=False)
        self.core = types.SimpleNamespace(settings=Settings(os.path.join(self.tmp, "settings.json")),
                                          data_dir=self.tmp, server=self.server, server_dir=lambda: self.sd,
                                          hub=types.SimpleNamespace(publish=lambda *a: self.published.append(a)))
        self.core.settings.update({"map": {"dir": os.path.join(self.tmp, "map")}})
        self.core.worldmap = WorldMap(self.core)
        os.makedirs(os.path.join(self.tmp, "map", "default"))
        with open(os.path.join(self.tmp, "map", "default", "index.json"), "w") as f:
            json.dump({"regions": [[0, 0, 1]]}, f)

    def route(self, method, path, body=None):
        from orbisfox import routes
        return routes.r.routes[(method, path)](self.core, body or {}, {})

    def rename(self, world, name):
        return self.route("POST", "/api/world/name", {"world": world, "name": name})

    def display_name(self):
        with open(self.wcfg) as f:
            return json.load(f).get("DisplayName")

    def map_worlds(self):
        with open(os.path.join(self.tmp, "map", "worlds.json")) as f:
            return {w["name"]: w["label"] for w in json.load(f)["worlds"]}

    def test_stopped_server_gets_the_display_name_now(self):
        r = self.rename("default", "  Altashioz  ")
        self.assertEqual(r, {"world": "default", "name": "Altashioz", "pending": False})
        self.assertEqual(self.display_name(), "Altashioz")
        self.assertTrue(os.path.isdir(os.path.dirname(self.wcfg)))     # folder not renamed
        self.assertEqual(self.map_worlds(), {"default": "Altashioz"})
        self.assertTrue(any(kind == "settings" for kind, *_ in self.published))

    def test_running_server_gets_it_on_the_next_start(self):
        from orbisfox.server import Supervisor
        self.server.alive = True
        self.assertTrue(self.rename("default", "Altashioz")["pending"])
        self.assertIsNone(self.display_name())
        self.assertTrue(self.route("GET", "/api/world/config")["worlds"][0]["pending_name"])
        logs = []
        fake = types.SimpleNamespace(core=types.SimpleNamespace(settings=self.core.settings, log_app=lambda m, **k: logs.append(m)))
        Supervisor._apply_world_names(fake, self.sd)
        self.assertEqual(self.display_name(), "Altashioz")
        self.assertIn("default", logs[0])

    def test_clearing_removes_it_and_is_not_adopted_back(self):
        self.rename("default", "Altashioz")
        self.server.alive = True
        self.rename("default", "")          # old DisplayName is still on disk until the restart
        self.route("GET", "/api/world/config")
        self.assertEqual(self.core.settings.get("world_names"), {"default": ""})
        self.server.alive = False
        self.rename("default", "default")   # same as the folder = no DisplayName
        self.assertIsNone(self.display_name())
        self.assertEqual(self.map_worlds(), {"default": "default"})

    def test_existing_display_name_is_adopted(self):
        with open(self.wcfg, "w") as f:
            json.dump({"DisplayName": "Altashioz"}, f)
        cfg = self.route("GET", "/api/world/config")
        self.assertEqual(cfg["worlds"][0]["display_name"], "Altashioz")
        self.assertFalse(cfg["worlds"][0]["pending_name"])
        self.assertEqual(self.core.settings.get("world_names"), {"default": "Altashioz"})

    def test_rejects_unknown_world_and_long_names(self):
        from orbisfox.httpd import ApiError
        for world, name in (("", "x"), ("nope", "x"), ("../default", "x"), ("default", "x" * 41)):
            with self.assertRaises(ApiError):
                self.rename(world, name)
        self.assertEqual(self.core.settings.get("world_names"), {})
