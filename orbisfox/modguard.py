"""Keeps the server's mod files from vanishing unnoticed.

Each time the server starts or stops, OrbisFox compares the mods folder with what was there last
time. A mod file (.jar or .zip, switched on or off) that disappeared is put back from OrbisFox's
own copy, and that is logged and shown loudly. New or changed mod files are copied in.

Removing a mod on purpose: if the same mod disappears again after OrbisFox put it back once,
OrbisFox takes that as deliberate and forgets it instead of restoring it a second time. A mod
replaced by another version of itself (BetterMap-1.3.11.jar -> BetterMap-1.3.12.jar) is never put
back, so two versions never load side by side.

Copies live in <data>/mod-safe; only mod files at the top of the mods folder are kept, not the
folders mods write their data to.
"""
import json
import os
import re
import shutil
import threading
import time

_MOD_RE = re.compile(r"\.(jar|zip)(\.disabled)?$", re.I)


def _base(name):
    """The mod's file name without '.disabled': switching a mod off is not removing it."""
    return name[: -len(".disabled")] if name.lower().endswith(".disabled") else name


def _stem(name):
    """'BetterMap-1.3.11.jar' -> 'bettermap': the same mod in another version shares it."""
    n = _MOD_RE.sub("", name)
    return re.sub(r"[-_ .]*v?\d[\w.+-]*$", "", n, flags=re.I).lower() or n.lower()


class ModGuard:
    def __init__(self, core):
        self.core = core
        self._lock = threading.Lock()

    @property
    def dir(self):
        return os.path.join(self.core.data_dir, "mod-safe")

    def _manifest_path(self):
        return os.path.join(self.dir, "manifest.json")

    def _load(self):
        try:
            with open(self._manifest_path(), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self._manifest_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self._manifest_path())

    @staticmethod
    def _present(mods_dir):
        """{base name: (actual file name, size, mtime)} for mod files at the top of the mods folder."""
        out = {}
        try:
            for n in os.listdir(mods_dir):
                p = os.path.join(mods_dir, n)
                if os.path.isfile(p) and _MOD_RE.search(n):
                    st = os.stat(p)
                    out[_base(n)] = (n, st.st_size, st.st_mtime)
        except OSError:
            pass
        return out

    def check(self, when):
        """Restores mod files that vanished since the last check, then records what is there now.
        Returns the base names restored. Never raises."""
        try:
            with self._lock:
                return self._check(when)
        except Exception as e:  # noqa: BLE001 - a safety net must never stop the server starting
            self.core.log_app(f"Mod safety check failed ({when}): {e}", level="warn")
            return []

    def _check(self, when):
        sd = self.core.server_dir()
        if not sd or not os.path.isdir(sd):
            return []
        mods_dir = os.path.join(sd, "mods")
        known = self._load()
        now = self._present(mods_dir)
        restored, forgotten = [], []
        stems = {_stem(b) for b in now}
        for base, rec in list(known.items()):
            if base in now:
                continue
            copy = os.path.join(self.dir, base)
            # Replaced by another version of the same mod (an update by hand), put back once
            # already, or nothing to put back: treat as removed on purpose.
            if _stem(base) in stems or rec.get("restored") or not os.path.isfile(copy):
                known.pop(base, None)
                if os.path.isfile(copy):
                    os.remove(copy)
                forgotten.append(base)
                continue
            os.makedirs(mods_dir, exist_ok=True)
            target = os.path.join(mods_dir, rec.get("file") or base)
            shutil.copy2(copy, target + ".orbisfox-new")
            os.replace(target + ".orbisfox-new", target)
            rec["restored"] = time.time()
            restored.append(rec.get("file") or base)
        now = self._present(mods_dir)
        os.makedirs(self.dir, exist_ok=True)
        for base, (fname, size, mtime) in now.items():
            rec = known.get(base) or {}
            copy = os.path.join(self.dir, base)
            if rec.get("size") != size or rec.get("mtime") != mtime or not os.path.isfile(copy):
                shutil.copy2(os.path.join(mods_dir, fname), copy + ".tmp")
                os.replace(copy + ".tmp", copy)
            # "Put back once" sticks until the mod file itself changes (an update by its owner).
            same = rec.get("size") == size and rec.get("mtime") == mtime
            known[base] = {"file": fname, "size": size, "mtime": mtime, "restored": rec.get("restored") if same else None}
        self._save(known)
        if restored:
            names = ", ".join(restored)
            self.core.log_app(f"MOD FILES WENT MISSING ({when}) and were put back from OrbisFox's copy: {names}. "
                              "Something outside OrbisFox removed them. If you removed them on purpose, delete "
                              "them again: OrbisFox won't put them back a second time.", level="error")
            self.core.toast("Missing mods put back",
                            f"{names} vanished from the mods folder ({when}). OrbisFox restored them. "
                            "If you removed them on purpose, delete them again.", "warn", 0)
        for base in forgotten:
            self.core.log_app(f"Mod {base} was removed again, so OrbisFox treats that as deliberate and "
                              "no longer keeps a copy.")
        return restored
