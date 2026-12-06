// Settings → Friends and remote viewing: the map at your own address behind a Cloudflare login,
// with the friends list kept here (see orbisfox/remote.py and orbisfox/cloudflare.py).
import { on } from "./store.js";
import { h, icon, api, act, clear, confirmBox, toast, ago } from "./util.js";

const STATE = {
  connected: ["Friends can connect", "ok"], connecting: ["Connecting to Cloudflare", "warn"],
  downloading: ["Getting cloudflared", "warn"], starting: ["Starting", "warn"], error: ["Problem", "bad"], off: ["Off", ""],
};

export function remoteSection() {
  const box = h("div", { id: "set-remote" }, h("div", { class: "empty" }, "Loading..."));
  let last = null;
  const draw = (st) => { last = st; render(box, st, () => draw(last)); };
  api("remote").then(draw).catch((e) => clear(box, h("div", { class: "note" }, icon("info"), e.message)));
  const off = on("remote", (st) => {
    if (!box.isConnected) { off(); return; }
    // Don't wipe what someone is typing; only the status parts change while busy.
    if (box.contains(document.activeElement) && document.activeElement.tagName === "INPUT") { last = st; updateBusy(box, st); return; }
    draw(st);
  });
  return box;
}

function copy(text, what) { navigator.clipboard.writeText(text); toast(`${what} copied`, text); }

function updateBusy(box, st) {
  const b = box.querySelector("[data-busy]");
  if (b) b.textContent = st.busy || "";
}

function intro() {
  return h("p", { class: "muted", style: { fontSize: "15px", lineHeight: "21px", marginTop: 0 } },
    "Friends open the map and Memories at your own web address. They sign in with their email (Cloudflare emails them a code), ",
    "and only the addresses on your list get in. Cloudflare checks the login, then OrbisFox checks it again. Your PC opens no ports, and your home address stays private.");
}

function render(box, st, redraw) {
  if (!st.configured) return renderSetup(box, st);
  const [label, cls] = STATE[st.state] || [st.state, ""];
  const sw = h("input", { type: "checkbox", checked: st.enabled, onchange: async (e) => {
    const r = await act("remote/enable", { on: e.target.checked }, e.target.checked ? "Remote viewing on" : "Remote viewing off");
    if (r) render(box, r, redraw); else e.target.checked = !e.target.checked;
  } });
  const email = h("input", { class: "input sm", type: "email", placeholder: "friend@example.com", autocomplete: "off" });
  const name = h("input", { class: "input sm", placeholder: "Name (optional)", style: { maxWidth: "180px" } });
  const add = async () => {
    if (!email.value.trim()) return;
    const r = await act("remote/friend", { action: "add", email: email.value.trim(), name: name.value.trim() }, `${email.value.trim()} can view the map`);
    if (r) render(box, r, redraw);
  };
  email.addEventListener("keydown", (e) => { if (e.key === "Enter") add(); });
  const seen = (t) => t ? `viewed ${ago(t)}` : "hasn't viewed yet";
  const row = (who, sub, actions) => h("div", { class: "item" }, h("div", { class: "hexav" }, (who[0] || "?").toUpperCase()),
    h("div", { class: "main" }, h("div", { class: "name" }, who), h("div", { class: "sub" }, sub)), actions ? h("div", { class: "acts" }, actions) : null);
  const days = Math.round((st.session_hours || 720) / 24);
  clear(box,
    intro(),
    h("div", { class: `note ${cls}`, style: { marginBottom: "12px" } }, icon(st.state === "connected" ? "check" : st.state === "error" ? "alert" : "wifi"),
      h("div", { class: "grow" }, h("b", null, label), st.message ? h("div", { class: "muted" }, st.message) : null,
        st.enabled && st.url ? h("div", { class: "mono", style: { marginTop: "4px", color: "var(--ink)" } }, st.url) : null),
      st.url ? h("div", { class: "row", style: { flex: "none" } },
        h("button", { class: "btn sm", onclick: () => copy(st.url, "Link") }, icon("copy", "sm"), "Copy link"),
        h("button", { class: "btn sm", onclick: () => window.open(st.url, "_blank", "noopener") }, icon("external", "sm"), "Open")) : null),
    h("label", { class: "switch", style: { marginBottom: "12px", alignItems: "flex-start" } }, sw, h("span", { class: "track", style: { marginTop: "2px" } }),
      h("span", null, "Let friends in", h("div", { class: "muted", style: { fontSize: "15px", lineHeight: "20px" } }, "Off stops the tunnel: the address shows an error until you turn it back on."))),
    h("div", { class: "label", style: { margin: "8px 0 6px" } }, "Who can view"),
    h("div", { class: "list" },
      row(`${st.owner} (you)`, seen(st.owner_last_seen)),
      st.friends.map((f) => row(f.name ? `${f.name}  ·  ${f.email}` : f.email, `added ${ago(f.added)}  ·  ${seen(f.last_seen)}`,
        h("button", { class: "btn ghost icon xs", "aria-label": `Remove ${f.email}`, title: "Remove", onclick: async () => {
          if (!(await confirmBox(`Remove ${f.name || f.email}?`, "They can't open the map from now on.", "Remove", true))) return;
          const r = await act("remote/friend", { action: "remove", email: f.email }, `${f.email} removed`);
          if (r) render(box, r, redraw);
        } }, icon("x", "sm"))))),
    h("div", { class: "row", style: { margin: "8px 0 12px" } }, email, name, h("button", { class: "btn sm primary", onclick: add }, icon("plus", "sm"), "Add friend")),
    h("p", { class: "muted", style: { fontSize: "14px", lineHeight: "20px" } },
      `Friends open the link, type their email and enter the code Cloudflare sends them. That device stays signed in for ${days} day${days === 1 ? "" : "s"}. `,
      "OBS on this PC: use ", h("span", { class: "mono", style: { color: "var(--ink)" } }, `${st.local_map}?overlay=1`), " (no sign-in needed). ",
      "OBS on another PC: add the link as a Browser source, right-click it, choose Interact and sign in once."),
    h("details", { style: { marginBottom: "12px" } }, h("summary", { class: "muted", style: { cursor: "pointer" } }, "Cloudflare settings"),
      h("div", { style: { marginTop: "10px" } }, renderSetup(h("div"), st, true), connection(st, (r) => render(box, r, redraw)),
        h("div", { class: "row", style: { marginTop: "8px" } },
          h("button", { class: "btn sm danger", onclick: async () => {
            if (!(await confirmBox("Remove from Cloudflare?", `OrbisFox deletes its tunnel, login and DNS record for ${st.host}. Friends can't connect until you set it up again. Your friends list stays here.`, "Remove", true))) return;
            const r = await act("remote/remove", {});
            if (r) { toast("Removed from Cloudflare", (r.problems || []).join(" ") || ""); render(box, r, redraw); }
          } }, icon("trash", "sm"), "Remove from Cloudflare")),
        st.log && st.log.length ? h("pre", { class: "mono", style: { fontSize: "12px", lineHeight: "17px", maxHeight: "180px", overflow: "auto", whiteSpace: "pre-wrap", marginTop: "10px", color: "var(--ink-muted)" } }, st.log.join("\n")) : null)));
}

// How the tunnel connects: HTTP/2 and the home-network address are what work with a VPN on.
function connection(st, done) {
  const pick = (key, choices, value) => h("select", { class: "input", onchange: async (e) => {
    const r = await act("remote/options", { [key]: e.target.value }, "Tunnel restarting with the new setting");
    if (r) done(r);
  } }, choices.map(([v, t]) => h("option", { value: v, selected: value === v }, t)));
  const field = (label, el, help) => h("label", { class: "field" }, h("span", { class: "label" }, label), el, help ? h("span", { class: "help" }, help) : null);
  const auto = st.origin_fallback ? "Automatic (using the home-network address: a VPN blocked 127.0.0.1)" : "Automatic (switches if a VPN blocks 127.0.0.1)";
  return h("div", { class: "field-row", style: { marginTop: "8px" } },
    field("Connect to Cloudflare over", pick("protocol", [["http2", "HTTP/2, TCP 443 (works through VPNs)"], ["quic", "QUIC, UDP 7844"], ["auto", "Let cloudflared choose"]], st.protocol || "http2"),
      "VPNs and firewalls often drop QUIC, which makes the link work only some of the time."),
    field("Tunnel reaches OrbisFox at", pick("origin", [["auto", auto], ["local", "This PC only (127.0.0.1)"], ["lan", "This PC's home-network address"]], st.origin || "auto"),
      st.reaches ? `Now: ${st.reaches}. Friends still need a Cloudflare login either way.` : null));
}

function renderSetup(box, st, again = false) {
  const host = h("input", { class: "input", value: st.host || "", placeholder: "hytale.example.com", autocomplete: "off" });
  const owner = h("input", { class: "input", type: "email", value: st.owner || "", placeholder: "you@example.com", autocomplete: "email" });
  const token = h("input", { class: "input", type: "password", autocomplete: "off",
    placeholder: st.has_api_token ? "Saved (paste a new one to replace it)" : "Paste the token" });
  const hours = h("select", { class: "input" }, [[24, "1 day"], [168, "1 week"], [720, "30 days"]].map(([v, t]) =>
    h("option", { value: v, selected: (st.session_hours || 720) === v }, t)));
  const busy = h("span", { class: "muted", "data-busy": "" }, st.busy || "");
  const go = h("button", { class: "btn primary", onclick: async () => {
    go.disabled = true;
    busy.textContent = "Talking to Cloudflare...";
    const r = await act("remote/setup", { host: host.value, owner: owner.value, token: token.value, session_hours: +hours.value },
      again ? "Cloudflare updated" : "Set up: friends on your list can open the link");
    go.disabled = false;
    busy.textContent = "";
    if (r) { const sec = box.closest("#set-remote") || box; render(sec, r, () => {}); }
  } }, icon("cloud", "sm"), again ? "Update Cloudflare" : "Set up");
  const field = (label, el, help) => h("label", { class: "field" }, h("span", { class: "label" }, label), el, help ? h("span", { class: "help" }, help) : null);
  clear(box,
    again ? null : intro(),
    again ? null : h("ol", { style: { margin: "0 0 14px", paddingLeft: "20px", fontSize: "15px", lineHeight: "22px" } },
      h("li", null, "In the Cloudflare dashboard, open ", h("b", null, "Zero Trust"), " once, pick a team name and the ", h("b", null, "Free"), " plan."),
      h("li", null, "Create an API token: ", h("b", null, "My Profile → API Tokens → Create Token → Create Custom Token"), ", with:",
        h("ul", { style: { margin: "4px 0", paddingLeft: "18px" } }, (st.permissions || []).map(([a, b, c]) => h("li", null, `${a}  ·  ${b}  ·  ${c}`))),
        "Account resources: your account. Zone resources: the domain you'll use."),
      h("li", null, "Fill in the boxes below and press Set up. OrbisFox creates the tunnel, the address and the login for you.")),
    h("div", { class: "field-row" },
      field("Address friends visit", host, "A name under your domain. The map is at /map."),
      field("Your email", owner, "You're always on the list.")),
    h("div", { class: "field-row" },
      field("Cloudflare API token", token, "Kept encrypted on this PC; never shown again."),
      field("Stay signed in for", hours)),
    h("div", { class: "row", style: { marginBottom: "12px" } }, go, busy));
  return box;
}
