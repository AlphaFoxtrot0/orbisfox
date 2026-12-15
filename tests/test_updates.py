"""Server updates notice a version installed outside OrbisFox and don't re-download it.

python -m unittest
"""
import os
import shutil
import tempfile
import threading
import types
import unittest
import zipfile
from unittest import mock

from orbisfox import hytale
from orbisfox.settings import Settings
from orbisfox.updates import Updates


def write_jar(path, version, mtime=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", f"Implementation-Version: {version}\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


class ManualInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        sd = os.path.join(self.tmp, "game", "Server")
        os.makedirs(sd)
        self.jar = os.path.join(sd, "HytaleServer.jar")
        write_jar(self.jar, "0.7.7", mtime=1_700_000_000)
        s = Settings(os.path.join(self.tmp, "s.json"))
        s.update({"server_dir": sd})
        self.published, self.logs = [], []
        self.core = types.SimpleNamespace(
            settings=s, data_dir=self.tmp, server=types.SimpleNamespace(running=True, alive=True),
            log_app=lambda m, **k: self.logs.append(m), toast=lambda *a, **k: None)
        self.up = Updates(self.core)
        self.core.publish_updates = lambda: self.published.append(self.up.info())

    def test_jar_replaced_with_same_mtime_reads_new_version(self):
        self.assertEqual(hytale.jar_version(self.jar), "0.7.7")
        write_jar(self.jar, "0.7.10", mtime=1_700_000_000)   # e.g. shutil.copy2 kept an old stamp
        self.assertEqual(hytale.jar_version(self.jar), "0.7.10")

    def test_panel_hears_about_a_console_install(self):
        self.up.latest = {"version": "0.7.8"}
        self.core.publish_updates()
        self.assertTrue(self.published[-1]["available"])
        self.up.notice_manual_install()
        self.assertEqual(len(self.published), 1)            # nothing changed, nothing sent
        write_jar(self.jar, "0.7.8", mtime=1_700_000_500)
        self.up.notice_manual_install()
        self.assertEqual(self.published[-1]["installed"], "0.7.8")
        self.assertFalse(self.published[-1]["available"])

    def test_download_rechecks_and_skips_when_already_current(self):
        self.up.latest = {"version": "0.7.8"}
        write_jar(self.jar, "0.7.8", mtime=1_700_000_500)   # installed by hand after the last check
        called = []
        with mock.patch.object(hytale, "latest_version", return_value={"version": "0.7.8"}), \
                mock.patch.object(Updates, "_install_builtin", lambda self: called.append("builtin")), \
                mock.patch.object(Updates, "_install_downloader", lambda self: called.append("dl")):
            self.up._lock.acquire()
            self.up._install("auto")
        self.assertEqual(called, [])
        self.assertIn("Already up to date (0.7.8)", self.up.message)
        self.assertEqual(self.up.steps[0]["state"], "done")
        self.assertTrue(all(s["state"] == "skip" for s in self.up.steps[1:]))
        self.assertFalse(self.up.busy)

    def test_download_goes_ahead_when_newer(self):
        self.up.latest = {"version": "0.7.8"}
        called = []
        with mock.patch.object(hytale, "latest_version", return_value={"version": "0.7.9"}), \
                mock.patch.object(Updates, "_install_downloader", lambda self: called.append("dl")):
            self.core.server.running = False
            self.up._lock.acquire()
            self.up._install("auto")
        self.assertEqual(called, ["dl"])
        self.assertEqual(self.up.latest["version"], "0.7.9")
        self.assertEqual(self.up.steps[0]["label"], "Check version (0.7.7 → 0.7.9)")

    def test_offline_recheck_uses_last_known_version(self):
        self.up.latest = {"version": "0.7.7"}
        with mock.patch.object(hytale, "latest_version", side_effect=OSError("offline")), \
                mock.patch.object(Updates, "_install_downloader", lambda self: self.fail("should not install")):
            self.up._lock.acquire()
            self.up._install("downloader")
        self.assertIn("Already up to date", self.up.message)


if __name__ == "__main__":
    unittest.main()
