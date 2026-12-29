"""Keeping OrbisFox's data: damaged files, interrupted saves, old data folders, other copies.

python -m unittest
"""
import json
import os
import shutil
import tempfile
import unittest

from orbisfox import storage
from orbisfox.settings import Settings


def tmpdir(test):
    d = tempfile.mkdtemp()
    test.addCleanup(shutil.rmtree, d, True)
    return d


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class SafeFiles(unittest.TestCase):
    def test_save_keeps_the_previous_version(self):
        d = tmpdir(self)
        p = os.path.join(d, "x.json")
        storage.write_json(p, {"v": 1})
        storage.write_json(p, {"v": 2})
        self.assertEqual(storage.read_json(p), {"v": 2})
        with open(p + ".bak") as f:
            self.assertEqual(json.load(f), {"v": 1})
        self.assertFalse(os.path.exists(p + ".tmp"))

    def test_damaged_file_falls_back_to_backup(self):
        d = tmpdir(self)
        p = os.path.join(d, "x.json")
        storage.write_json(p, {"v": 1})
        storage.write_json(p, {"v": 2})
        write(p, '{"v": 2, "half-writt')          # a power cut mid-write (without OrbisFox's fsync)
        notes = []
        self.assertEqual(storage.read_json(p, log=notes.append), {"v": 1})
        self.assertTrue(notes and "damaged" in notes[0])
        self.assertTrue(any(n.startswith("x.json.damaged-") for n in os.listdir(d)))
        self.assertEqual(storage.read_json(p), {"v": 1})   # repaired on disk

    def test_interrupted_swap_uses_backup(self):
        d = tmpdir(self)
        p = os.path.join(d, "x.json")
        storage.write_json(p, {"v": 1})
        storage.write_json(p, {"v": 2})
        os.remove(p)                                   # killed between the two renames
        self.assertEqual(storage.read_json(p), {"v": 1})

    def test_unreadable_is_never_replaced_silently(self):
        d = tmpdir(self)
        p = os.path.join(d, "x.json")
        write(p, "garbage{")
        with self.assertRaises(storage.Unreadable):
            storage.read_json(p, {})
        aside = [n for n in os.listdir(d) if n.startswith("x.json.damaged-")]
        self.assertEqual(len(aside), 1)
        with open(os.path.join(d, aside[0])) as f:
            self.assertEqual(f.read(), "garbage{")
        self.assertEqual(storage.read_json(os.path.join(d, "missing.json"), {"d": 1}), {"d": 1})

    def test_settings_keep_the_damaged_file_and_say_so(self):
        d = tmpdir(self)
        p = os.path.join(d, "settings.json")
        write(p, '{"server_dir": "/srv/hytale/Server", ')
        s = Settings(p)
        self.assertIsNotNone(s.load_problem)
        s.update({"track_gpu": True})                 # a later save can't destroy the original
        aside = [n for n in os.listdir(d) if n.startswith("settings.json.damaged-")]
        with open(os.path.join(d, aside[0])) as f:
            self.assertIn("/srv/hytale/Server", f.read())

    def test_settings_survive_a_damaged_save(self):
        d = tmpdir(self)
        p = os.path.join(d, "settings.json")
        Settings(p).update({"server_dir": "/srv/hytale/Server"})
        Settings(p).update({"track_gpu": True})
        write(p, "")                                   # zero-length file after a power cut
        s = Settings(p)
        self.assertEqual(s["server_dir"], "/srv/hytale/Server")
        self.assertIsNone(s.load_problem)
        self.assertTrue(s.recovered)


class MovingAndCopies(unittest.TestCase):
    def test_old_data_folder_moves_once(self):
        root = tmpdir(self)
        legacy, new = os.path.join(root, "app", "data"), os.path.join(root, "user")
        write(os.path.join(legacy, "settings.json"), '{"server_dir": "D:/S"}')
        write(os.path.join(legacy, "players.json"), "{}")
        write(os.path.join(legacy, "map", "worlds.json"), "{}")
        write(os.path.join(legacy, "window", "Default", "x"), "browser profile")
        write(os.path.join(legacy, "backups", "orbisfox-1.zip"), "zip")   # in a temporary folder: moved
        msg = storage.migrate_legacy(new, legacy)
        self.assertIn("Moved", msg)
        self.assertTrue(os.path.isfile(os.path.join(new, "settings.json")))
        self.assertTrue(os.path.isfile(os.path.join(new, "map", "worlds.json")))
        self.assertFalse(os.path.exists(os.path.join(new, "window")))
        self.assertTrue(os.path.isfile(os.path.join(new, "backups", "orbisfox-1.zip")))
        self.assertTrue(os.path.isfile(os.path.join(legacy, "MOVED.txt")))
        # Never twice, and never over data already in the new place.
        write(os.path.join(legacy, "settings.json"), '{"server_dir": "OLD"}')
        self.assertIsNone(storage.migrate_legacy(new, legacy))
        self.assertEqual(storage.read_json(os.path.join(new, "settings.json"))["server_dir"], "D:/S")

    def test_backups_stay_put_unless_the_old_folder_is_temporary(self):
        root = tmpdir(self)
        legacy, new = os.path.join(root, "app", "data"), os.path.join(root, "user")
        write(os.path.join(legacy, "settings.json"), '{"server_dir": "D:/S"}')
        write(os.path.join(legacy, "backups", "orbisfox-1.zip"), "zip")
        real = storage.is_temporary
        storage.is_temporary = lambda path=None: False      # an ordinary install folder
        self.addCleanup(setattr, storage, "is_temporary", real)
        storage.migrate_legacy(new, legacy)
        self.assertTrue(os.path.isfile(os.path.join(legacy, "backups", "orbisfox-1.zip")))
        self.assertEqual(storage.read_json(os.path.join(new, "settings.json"))["backups"]["dir"],
                         os.path.join(legacy, "backups"))

    def test_an_older_copy_hands_over_to_the_newer_one(self):
        root = tmpdir(self)
        data, new_app, old_app = (os.path.join(root, n) for n in ("data", "new", "old"))
        for app, ver in ((new_app, "1.3.1"), (old_app, "1.2.0")):
            write(os.path.join(app, "orbisfox.pyw"), "")
            write(os.path.join(app, "orbisfox", "__init__.py"), f'__version__ = "{ver}"\n')
        storage.register(data, "1.3.1", new_app)
        self.assertEqual(storage.newer_copy(data, "1.2.0", old_app), new_app)
        self.assertIsNone(storage.newer_copy(data, "1.3.1", new_app))
        self.assertIsNone(storage.newer_copy(data, "1.4.0", old_app))
        os.remove(os.path.join(new_app, "orbisfox.pyw"))   # the newer copy was deleted: carry on
        self.assertIsNone(storage.newer_copy(data, "1.2.0", old_app))

    def test_installing_a_temporary_copy(self):
        dest = os.path.join(tmpdir(self), "Programs", "OrbisFox")
        storage.install_copy(dest)
        self.assertTrue(os.path.isfile(os.path.join(dest, "orbisfox.pyw")))
        self.assertTrue(os.path.isfile(os.path.join(dest, "orbisfox", "storage.py")))
        for left_out in ("data", "data-demo", ".git"):
            self.assertFalse(os.path.exists(os.path.join(dest, left_out)))
        storage.install_copy(dest)      # again over an existing install (an update): fine

    def test_temporary_copies(self):
        self.assertTrue(storage.is_temporary(os.path.join(tempfile.gettempdir(), "Temp1_orbisfox-1.2.0.zip", "orbisfox-1.2.0")))
        self.assertTrue(storage.is_temporary(r"C:\Users\x\AppData\Local\Temp\Temp1_orbisfox.zip\orbisfox"))
        self.assertFalse(storage.is_temporary(r"C:\OrbisFox"))

    def test_finding_and_restoring_another_copys_settings(self):
        root = tmpdir(self)      # inside the temp folder, one of the places OrbisFox looks
        other = os.path.join(root, "Temp1_orbisfox.zip", "orbisfox-1.3.0")
        write(os.path.join(other, "orbisfox.pyw"), "")
        write(os.path.join(other, "orbisfox", "__init__.py"), '__version__ = "1.3.0"\n')
        write(os.path.join(other, "data", "settings.json"), '{"server_dir": "D:/Hytale/Server"}')
        write(os.path.join(other, "data", "map", "worlds.json"), "{}")
        write(os.path.join(other, "data", "app.json"), '{"app_dir": "elsewhere"}')
        mine = os.path.join(root, "mine")
        write(os.path.join(mine, "settings.json"), '{"server_dir": ""}')
        found = storage.find_other_data(mine, budget_s=10)
        match = [f for f in found if os.path.normcase(f["path"]) == os.path.normcase(os.path.join(other, "data"))]
        self.assertEqual(len(match), 1)
        self.assertEqual((match[0]["server_dir"], match[0]["version"], match[0]["temporary"], match[0]["map"]),
                         ("D:/Hytale/Server", "1.3.0", True, True))
        keep = storage.adopt(match[0]["path"], mine)
        self.assertEqual(storage.read_json(os.path.join(mine, "settings.json"))["server_dir"], "D:/Hytale/Server")
        self.assertTrue(os.path.isfile(os.path.join(mine, "map", "worlds.json")))
        self.assertFalse(os.path.exists(os.path.join(mine, "app.json")))
        self.assertTrue(os.path.isfile(os.path.join(keep, "settings.json")))   # what was there is kept

    @unittest.skipIf(os.name == "nt", "Linux")
    def test_settings_from_a_windows_pc(self):
        f = os.path.join(tmpdir(self), "settings.json")
        write(f, json.dumps({"server_dir": "C:\\HytaleServer\\server\\Server", "ram_max_gb": 8, "java": "",
                             "backups": {"dir": "D:/Backups", "keep": 7}, "map": {"dir": "/srv/map"}}))
        s = Settings(f)
        self.assertEqual((s["server_dir"], s["backups"]["dir"], s["map"]["dir"]), ("", "", "/srv/map"))
        self.assertEqual((s["ram_max_gb"], s["backups"]["keep"]), (8, 7))
        self.assertIn("D:/Backups", s.recovered[-1])

    @unittest.skipIf(os.name == "nt", "file modes")
    def test_saved_files_are_private(self):
        d = os.path.join(tmpdir(self), "data")
        write(os.path.join(d, "settings.json"), "{}")
        os.chmod(os.path.join(d, "settings.json"), 0o644)
        storage.make_private(d)
        for _ in range(2):
            self.assertEqual(os.stat(os.path.join(d, "settings.json")).st_mode & 0o777, 0o600)
            write(os.path.join(d, "settings.json.tmp"), "left over")
            storage.write_json(os.path.join(d, "settings.json"), {"a": 1})
        self.assertEqual(os.stat(os.path.join(d, "settings.json.bak")).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
