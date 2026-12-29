// Signing in, trusted devices, and the code that opens protected settings.
//
// A trusted device keeps its own secret in this browser and uses it to sign in again by itself after
// a dropped connection or a restart. The password is only asked for when that trust has run out.
import { on } from "./store.js";
import { h, icon, api, act, auth, setToken, frame, modal, confirmBox, toast, clear, ago } from "./util.js";

const KEY = "orbisfox-device";
export let me = { local: false };
let CMD = "python -m orbisfox";      // how commands are run on this server PC
const hello = async () => { const d = await (await fetch("/api/hello")).json(); CMD = d.command || CMD; return d; };

const saved = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
function keep(r) {
  if (r.secret) { try { localStorage.setItem(KEY, JSON.stringify({ device: r.device, secret: r.secret })); } catch { /* storage off: signs in again next time */ } }
  setToken(r.token);
}

async function post(path, body) {
  const res = await fetch(`/api/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const d = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(d.error || "Sign-in failed"), { status: res.status });
  return d;
}

const guess = () => {
  const p = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "";
  return /mac/i.test(p) ? "Mac" : /win/i.test(p) ? "Windows PC" : /android/i.test(navigator.userAgent) ? "Android" : /iphone|ipad/i.test(p) ? "iPhone or iPad" : "Linux PC";
};

// Signs in with this device's own secret. False when it has none or it is no longer accepted.
let resuming = null;
export function resume() {
  return resuming ||= (async () => {
    const dev = saved();
    if (!dev.device) return false;
    try { keep(await post("session", dev)); return true; }
    catch (e) { if (e.status === 401) return false; throw e; }
  })().finally(() => { resuming = null; });
}
auth.resume = resume;

async function refreshMe() {
  try { me = await api("session"); } catch { /* keep what we knew */ }
  drawChip();
}

export async function signIn() {
  hello().catch(() => {});
  // OrbisFox's own window on the server PC arrives with a one-use ticket.
  const t = /[#&]ticket=([\w-]+)/.exec(location.hash);
  if (t) {
    history.replaceState(null, "", location.pathname);
    try { keep(await post("session", { ticket: t[1], name: "This PC", ...saved() })); await refreshMe(); return; }
    catch { /* used already (the page was reloaded): this window's own secret still works */ }
  }
  for (;;) {
    try { if (!(await resume())) await gate(); break; }
    catch { await new Promise((r) => setTimeout(r, 2000)); }   // OrbisFox is restarting
  }
  await refreshMe();
}

// The event stream dropped: come back quietly, or ask when this device is no longer trusted.
let asking = null;
export async function resumeOrAsk() {
  if (await resume()) return;
  asking ||= gate().finally(() => { asking = null; });
  await asking;
  await refreshMe();
}

function gate(cancel) {
  return new Promise((resolve) => {
    const err = h("div", { role: "alert", style: { color: "var(--ember)", minHeight: "22px", textAlign: "center" } });
    const box = h("div", { style: { display: "contents" } });
    const g = h("div", { class: "gate" }, frame("box", h("img", { src: "img/mark-256.png", alt: "" }),
      h("h1", null, "Orbis", h("span", { style: { color: "var(--fox)" } }, "Fox")), box));
    const done = (r) => { keep(r); g.remove(); resolve(true); };
    const step = (text, inputs, label, go) => {
      const btn = h("button", { class: "btn primary" }, label);
      const run = async () => {
        btn.disabled = true;
        err.textContent = "";
        try { await go(); } catch (e) { err.textContent = e.message; if (e.status === 410) password(); else inputs[inputs.length - 1].select(); }
        finally { btn.disabled = false; }
      };
      btn.onclick = run;
      for (const i of inputs) i.onkeydown = (e) => { if (e.key === "Enter") run(); };
      clear(box, h("p", null, text), inputs, err, btn, cancel ? h("button", { class: "btn ghost sm", onclick: () => { g.remove(); resolve(false); } }, "Not now") : null);
      setTimeout(() => inputs[inputs.length - 1].focus(), 50);
    };
    const password = async () => {
      const known = !!saved().device;
      const name = h("input", { class: "input", value: guess(), maxlength: 40, "aria-label": "Name for this device" });
      const pw = h("input", { class: "input", type: "password", placeholder: "Panel password", autocomplete: "current-password", "aria-label": "Panel password" });
      step(known ? "Enter the panel password to renew this device." : "Name this device and enter the panel password.", known ? [pw] : [name, pw], "Continue", async () => {
        const r = await post("login", { password: pw.value, name: name.value, ...saved() });
        if (r.token) return done(r);
        code(r.pair);
      });
      try {
        if (!(await hello()).password) err.textContent = `No panel password is set yet. On the server PC, open OrbisFox from its shortcut, or run: ${CMD} --set-password`;
      } catch { /* the sign-in itself will say */ }
    };
    const code = (pair) => {
      const c = h("input", { class: "input mono", placeholder: "0000-0000", inputmode: "numeric", autocomplete: "one-time-code", maxlength: 12, "aria-label": "Code", style: { textAlign: "center" } });
      step(`Now enter the code from the server PC. An OrbisFox window there shows it, or run: ${CMD} --device-code`,
        [c], "Trust this device", async () => done(await post("pair", { pair, code: c.value })));
    };
    password();
    document.body.append(g);
  });
}

// ---------------------------------------------------------------------------- renewing
const chip = h("button", { class: "btn sm hidden", onclick: () => renew() }, icon("shield", "sm"), h("span"));
export const renewChip = () => chip;
function drawChip() {
  chip.classList.toggle("hidden", !me.remind);
  const days = Math.ceil((me.expires - Date.now() / 1000) / 86400);
  chip.querySelector("span").textContent = days > 0 ? `Renew sign-in (${days} day${days === 1 ? "" : "s"} left)` : "Renew sign-in";
}
async function renew() {
  if (await gate(true)) { await refreshMe(); toast("Sign-in renewed"); }
}

// ---------------------------------------------------------------------------- protected settings
auth.unlock = (why) => new Promise((resolve) => {
  let ok = false;
  const c = h("input", { class: "input mono", placeholder: "0000-0000", inputmode: "numeric", maxlength: 12 });
  const err = h("span", { role: "alert", style: { color: "var(--ember)" } });
  const m = modal({
    title: "Code from the server PC",
    body: h("div", { class: "field" }, h("p", { style: { marginTop: 0 } }, why), c, err,
      h("span", { class: "help" }, `On the server PC, run: ${CMD} --unlock. This device may then change protected settings for 15 minutes.`)),
    actions: [{ label: "Cancel" }, { label: "Unlock", cls: "primary", onclick: async () => {
      try { await api("unlock", { code: c.value }); ok = true; await refreshMe(); return true; }
      catch (e) { err.textContent = e.message; c.select(); return false; }
    } }],
    onClose: () => resolve(ok),
  });
  c.addEventListener("keydown", (e) => { if (e.key === "Enter") m.el.querySelector(".modal-foot .primary").click(); });
});

// ---------------------------------------------------------------------------- the list in Settings
const day = (t) => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });

export function deviceSection() {
  const slot = h("div", { style: { marginBottom: "16px" } });
  const draw = async () => {
    let d;
    try { d = await api("devices"); } catch (e) { slot.textContent = e.message; return; }
    clear(slot,
      d.waiting.map((w) => h("div", { class: "note warn" }, icon("shield"), h("div", null,
        h("b", null, `${w.name} (${w.ip}) wants to connect. `),
        w.code ? ["Its code: ", h("b", { class: "mono" }, w.code)] : "Its code is shown on the server PC."))),
      h("div", { class: "list" }, d.devices.map((x) => h("div", { class: "row", style: { padding: "8px 0" } },
        h("div", { class: "grow" }, h("b", null, x.name), x.current ? " (this device)" : "",
          h("div", { class: "muted", style: { fontSize: "15px" } }, `Last seen ${ago(x.last_seen)} · ${x.expired ? "needs the password again" : `trusted until ${day(x.expires)}`}`)),
        x.current ? h("button", { class: "btn sm", onclick: async () => { await renew(); draw(); } }, "Renew now") : null,
        h("button", { class: "btn sm danger", onclick: async () => {
          if (await confirmBox(`Remove ${x.name}?`, "It is signed out right away and needs the password and a new code to come back.", "Remove", true)
            && await act("devices/revoke", { id: x.id }, `${x.name} removed`) && !x.current) draw();
        } }, "Remove")))));
  };
  const off = on("devices", () => (slot.isConnected ? draw() : off()));
  draw();
  return h("div", { class: "field" }, h("span", { class: "label" }, "Trusted devices"), slot);
}

export function watchDevices() {
  setInterval(refreshMe, 3600e3);
  on("snapshot", refreshMe);
  on("devices", async () => {
    if (!me.local) return;
    try {
      for (const w of (await api("devices")).waiting) {
        toast(`${w.name} wants to connect`, `Code: ${w.code}. If this isn't you, ignore it and change the panel password.`, "warn", 60000);
      }
    } catch { /* the list in Settings shows it too */ }
  });
}
