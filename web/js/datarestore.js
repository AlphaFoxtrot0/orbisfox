// Restoring settings that stayed behind in another copy of OrbisFox (see orbisfox/storage.py).
import { h, icon, api, act, clear, confirmBox, toast, ago } from "./util.js";

export function otherCopies({ auto = true } = {}) {
  const box = h("div");
  (async () => {
    if (!auto) clear(box, h("div", { class: "muted", style: { margin: "8px 0" } }, "Looking for other copies of OrbisFox on this PC..."));
    let r;
    try { r = await api("app/other-data"); } catch { clear(box); return; }
    if (!r.found.length) {
      clear(box, auto ? null : h("div", { class: "muted", style: { margin: "8px 0" } }, "No other copies with settings were found."));
      return;
    }
    clear(box, h("div", { class: "note", style: { margin: "8px 0 12px", textAlign: "left" } }, icon("info"),
      h("div", { class: "grow" },
        h("b", null, r.found.length === 1 ? "Found settings from another copy of OrbisFox" : "Found settings from other copies of OrbisFox"),
        h("div", { class: "list", style: { marginTop: "6px" } }, r.found.slice(0, 5).map((f) => h("div", { class: "item" },
          h("div", { class: "main" },
            h("div", { class: "name" }, f.server_dir || "No server folder set"),
            h("div", { class: "sub" }, [f.version ? `OrbisFox ${f.version}` : null, f.modified ? `last used ${ago(f.modified)}` : null,
              f.map ? "map" : null, f.players ? "player stats" : null, f.temporary ? "temporary folder" : null].filter(Boolean).join("  ·  ")),
            h("div", { class: "mono", style: { fontSize: "12px", color: "var(--ink-muted)", wordBreak: "break-all" } }, f.path)),
          h("div", { class: "acts" }, h("button", { class: "btn sm primary", onclick: () => adopt(f) }, "Use these"))))))));
  })();
  return box;
}

async function adopt(f) {
  const ok = await confirmBox("Use these settings?",
    `OrbisFox copies the settings, map and player stats from ${f.path} and restarts. What it has now is kept in a "replaced" folder, so nothing is lost.`,
    "Use and restart");
  if (!ok) return;
  const r = await act("app/adopt-data", { path: f.path });
  if (r) toast("Restarting OrbisFox", "It reconnects by itself in a few seconds.", "info", 12000);
}
