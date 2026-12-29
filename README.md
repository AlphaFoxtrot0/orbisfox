<p align="center"><img src="assets/orbisfox-512.png" width="128" alt="OrbisFox"></p>

<h1 align="center">OrbisFox</h1>

<p align="center"><b>A modern control panel for Hytale dedicated servers.</b><br>
Live console, one-click restarts, backups, updates, whitelist and operators, player pings and stats,
an explored-world map and Memories page you can share on stream, and a watchdog that rescues a server
bogged down by too many loaded chunks.</p>

<p align="center"><img src="docs/img/overview.png" alt="OrbisFox: the console in the middle, server controls and live CPU, memory and tick rate on top, players with pings on the right"></p>

OrbisFox replaces the bare terminal window your Hytale server runs in. It starts the server
itself, so the console stays front and centre, but everything around it is a click away. Closing
the window does not stop the server; it keeps running until you stop it. You can open the panel
again from the desktop shortcut, or from your phone if you turn on network access.

No extra packages are needed: OrbisFox is plain Python. It works on Windows (with a native
app window) and on Linux (open it in a browser).

## Features

**Console**
- Live, colour-coded server output with filters (chat, players, problems) and search
- Command line with autocomplete for every vanilla command and player name, plus history
- Send as **Say** (chat), **Notice** (on-screen) or **Title** (big title on every screen)
- Quick buttons: who's online, save world, time of day, weather, announce, back up, unload idle chunks

**Server control**
- Start, stop and **restart** without closing the window, optionally after warning players (1 or 5 minutes)
- Force stop for a hung server; automatic restart after a crash (with crash-loop protection)
- Daily scheduled restarts with countdown warnings
- **Nobody online, no waiting:** every warning countdown is skipped when the server is empty, and a
  countdown finishes early if everyone leaves
- **Operators can veto** anything OrbisFox does on its own that would take the server down (scheduled
  restarts, watchdog recovery restarts, automatic updates): operators online get a private message and
  type **`/veto`** to cancel. A cancelled scheduled restart is skipped until its next time, a cancelled
  update waits until nobody is online, and a cancelled recovery restart only tries again after 5 minutes
  (adjustable) if the server is still struggling. A restart or stop you start from the panel with a
  warning can be vetoed too (no cool-down: start it again if you meant it)
- Signs the server in to Hytale: shows the device code to enter when the server asks
- **Drop in an existing server:** OrbisFox reads its `start.bat`/`start.sh` (or any script that runs
  `HytaleServer.jar`), `jvm.options` and `config.json`, and starts it the same way: Java, memory, JVM flags,
  server options, port, backup and update settings. It refuses to start a second copy while the old
  start.bat window is still running it

**Players**
- Online players with **ping**, world, position and session time
- Kick, ban, unban, operator, whitelist, game mode, teleport, give item, locate
- **Stats**: playtime, sessions, **distance walked, deaths, mobs killed, PvP kills**, with a leaderboard
  and a sortable full table, plus a feed of recent deaths and kills. Playtime and sessions from before
  OrbisFox are read from the server's own logs; Hytale doesn't record the other stats, so they count
  from when OrbisFox (with its plugin) started watching

**Access**
- Whitelist on or off (as the running server reports it), add and remove players; operators, including
  players who are offline (OrbisFox finds their UUID, which Hytale needs); bans with reasons

**World**
- Day/night dial: dawn, midday, dusk, midnight, pause time
- Weather; view distance and player limit **live**; server name, message of the day, password, game mode

**Backups**
- One-click backup of the world, player data, server settings and (optionally) mods, saved first
  so the copy is consistent
- **Last backup** always visible in the top bar; automatic backups every N minutes; keep the newest N
- Restore with a safety backup made first; download any backup
- Also lists the server's own built-in backups (`--backup`)

**Updates**
- Checks Hytale's update channel and shows when a new server version is out
- **Installs it for you:** backs up, warns players, applies the update, restarts. It uses the server's
  built-in updater when the server is running, or Hytale's official downloader when it is stopped.
  Your world, settings and mods are never touched.
- Install with a 1-minute warning, or **install now** without one
- Release or pre-release channel; automatic installs when nobody is online, or even with players on
  (5-minute warning, operators can `/veto`)

**Performance**
- CPU and memory of the server process and of the whole PC (GPU optional); Java heap after garbage
  collection; time spent in GC; tick rate per world; loaded chunks
- Plain-language suggestions with an **Apply** button (memory size, view distance, safety options)
- **Watchdog** for the "too many chunks" freeze (see below)

**World map**
- Everything players have explored, drawn from the in-game map the server already makes, so it costs the
  server nothing. Your browser does the drawing
- Players on the map, plus a **Loaded chunks** overlay that shows where the server's memory is going
- **Share it** read-only on your network for a second screen, a phone or **OBS** (`&overlay=1`), or upload
  the map folder to any static web host. See [docs/world-map.md](docs/world-map.md)
- **Friends anywhere, with a login:** put the map at your own address (say `https://hytale.example.com/map`)
  behind Cloudflare. Only the emails you list in OrbisFox get in (they sign in with a code sent to their
  email); OrbisFox sets up the tunnel, address and login in your Cloudflare account and checks every
  request itself too. No router ports. See [docs/world-map.md](docs/world-map.md)
- A **Memories** page on the same site: how many creature memories the server has restored, who is
  carrying which (and where they found them), and every memory nobody has found yet, with the **zones
  and biomes** the creature lives in, day or night, and whether you must defeat it. Read straight from
  the game files, no plugin needed. Link straight to it with `?view=memories`

**Also**
- Mods: list, enable and disable; past server logs viewer
- Open the panel from other devices on your network, behind a password
- Starts with Windows (optional), desktop and Start menu shortcuts
- **Keeps itself up to date:** when a new OrbisFox version is pushed to GitHub, the panel offers it.
  One click downloads it, restarts OrbisFox (stopping and restarting the server around it, with a warning
  if anyone is online) and keeps your data folder as it is. Or let it install on its own when nobody is online

## The "too many chunks" freeze

When players spread out and explore, the server can grind to a halt until it is restarted. That
happens because every loaded chunk lives in the server's memory. Once memory is nearly full, Java
spends its time collecting garbage instead of running the world.

OrbisFox watches for it: memory after garbage collection, time spent paused, the server's own
slow-tick warnings, and with the plugin, whether each world thread is still responding. When it
finds trouble it steps in gently, in this order:

1. Lowers the view distance while memory is tight, then raises it back once things are calm.
2. Asks the server to unload chunks nobody needs.
3. Warns players and restarts, if nothing else helps. Operators online can `/veto` it.

The full explanation, with what Hytale itself has fixed so far, is in
**[docs/chunk-freeze.md](docs/chunk-freeze.md)**.

<p align="center"><img src="docs/img/map.png" width="49%" alt="World map: explored terrain with player markers, and buttons to share the map">
<img src="docs/img/performance.png" width="49%" alt="Performance panel: health, heap after garbage collection, time in GC, loaded chunks, CPU and memory charts"></p>

<p align="center"><img src="docs/img/memories.png" width="80%" alt="Memories page of the map site: restored count, filters, and missing creatures grouped by category with their zones, biomes and time of day"></p>

## Getting started (Windows)

1. **Install Python 3.10 or newer** from https://www.python.org/downloads/ and tick *Add python.exe
   to PATH*. Your server PC already has Java 25 for Hytale; OrbisFox finds it.
2. **Download OrbisFox.** Use *Code → Download ZIP* on GitHub and **unzip it** (right-click → *Extract
   All*) somewhere permanent, such as `C:\OrbisFox`, or `git clone` it. Don't run it from inside the
   ZIP: Windows unpacks it to a temporary folder that it deletes later. If that happens anyway,
   OrbisFox says so and offers to install itself properly.
3. Run **`Install.bat`** to add desktop and Start menu shortcuts, then open **OrbisFox**.
4. Pick your server folder: the one that holds `HytaleServer.jar` (the `Server` folder of the
   official download). Paste its path, press **Browse** to pick it in OrbisFox's own folder browser, or
   let **Find servers on this PC** look for it. OrbisFox imports your existing setup from `start.bat`, `jvm.options` and
   `config.json` and shows what it found in Settings. **Close the old server window (start.bat)
   first**, then press **Start**.
5. Optional: open *Mods and logs* and press **Install plugin** to add the OrbisFox Bridge plugin,
   then restart the server.

The first time the server starts, it may ask to be signed in to Hytale. OrbisFox shows the link and
the code; afterwards press *Remember sign-in* so it stays signed in across restarts.

Want to look around first? Run **`Demo.bat`**. It starts OrbisFox with a pretend server, made-up
players, a fake map and made-up memories, in a separate data folder. Type `stress` in its console to
watch the watchdog deal with a chunk overload, `calm` to end it, and `mockveto` to play an operator
typing `/veto`.

### Linux

As a service that starts with the PC, under its own locked-down user (see [docs/linux.md](docs/linux.md)):

```sh
sudo sh tools/install-linux.sh
sudo orbisfox --set-password
```

Or just to try it: `python3 -m orbisfox --background`, then `--set-password`, and after entering that
password at `http://127.0.0.1:8765`, `--device-code`.

## The OrbisFox Bridge plugin

The server console doesn't show pings, kills, distance walked, tick rates, or which chunks are
loaded. The small **OrbisFox Bridge** plugin (`plugin/`) reports those to OrbisFox over
`127.0.0.1` only, and only when OrbisFox started the server. Each start uses a fresh random token.
It also adds the operators' **`/veto`** command and builds the **world map** from map images the
server has already drawn. Without the plugin, OrbisFox still works; those parts just show as
unavailable.

Install it from the panel (*Mods and logs → Install plugin*), or copy `OrbisFoxBridge.jar` from the
latest GitHub release into your server's `mods` folder. To build it yourself, see
[plugin/README.md](plugin/README.md).

## Using the panel from other devices

Set a password first (Settings → *Panel access*, or `python -m orbisfox --set-password` in a terminal).
Then pick how the other device reaches the server PC:

- **SSH tunnel (safest).** Leave *Allow other devices on my network* off. On the other computer run
  `ssh -N -L 8765:127.0.0.1:8765 user@server-pc` and open `http://127.0.0.1:8765`. Everything is encrypted
  and the panel itself is never on the network.
- **Your home network.** Turn on *Allow other devices on my network*, restart OrbisFox and browse to
  `http://<server-PC-IP>:8765`. This is plain HTTP: use it only on a network you trust.

Do **not** forward the panel's port on your router. For access from outside your home, use a VPN.

**Trusted devices.** A new device needs the password *and* a code that only the server PC shows, in an
OrbisFox window there or with `python -m orbisfox --device-code`. After that it signs in by itself, also
when the connection drops or OrbisFox restarts. It asks for the password again every 30 days (you can
change that), with a *Renew sign-in* button from a week before. A device in use is never interrupted:
it keeps working until it hasn't been used for a day, for at most a week past the date. *Settings → Panel
access* lists the devices; removing one signs it out at once.

**Protected settings.** Settings that decide what runs on the server PC (server folder, Java, launch
arguments, the downloader, backup and map folders, network access) can only be changed in the OrbisFox
window there, or with a code from `python -m orbisfox --unlock`, which opens them for 15 minutes.

| On the server PC | |
|---|---|
| `--set-password` | set the panel password (also when you forgot it) |
| `--device-code` | the code for a device that is signing in |
| `--unlock` | a code for changing protected settings from another device |
| `--devices`, `--revoke ID` | list trusted devices, stop trusting one |

These work over SSH on a server without a screen. Run them as the user OrbisFox runs as.

## Where things are kept

OrbisFox keeps its settings, the map, player stats, backups and its own log in one folder per
Windows user: **`%LOCALAPPDATA%\OrbisFox`** (on Linux `~/.local/share/orbisfox`). Every copy of
OrbisFox on the PC uses it, updates never touch it, and deleting or re-downloading the program folder
doesn't lose anything. OrbisFox 1.3.0 and older kept a `data` folder inside the program folder; it is
moved over the first time a newer version starts (existing backups stay where they are, and the
settings point to them). Put an empty `portable.txt` in the program folder to keep data there instead.

Saves are power-cut safe: each file is written in full and flushed to disk before it replaces the old
one, and the previous version is kept as `<name>.bak`. If a file is ever damaged, OrbisFox uses the
backup and keeps the damaged file aside; it never quietly starts over with default settings.

| | |
|---|---|
| Panel | `http://127.0.0.1:8765` (this PC only, unless you allow your network). Open it from the shortcut, which signs you in |
| Trusted devices | `%LOCALAPPDATA%\OrbisFox\devices.json` (hashes only) |
| Settings | `%LOCALAPPDATA%\OrbisFox\settings.json` |
| Backups | `%LOCALAPPDATA%\OrbisFox\backups\orbisfox-<date>-<reason>.zip` (or the folder you choose) |
| Stats | `%LOCALAPPDATA%\OrbisFox\players.json` |
| Map | `%LOCALAPPDATA%\OrbisFox\map\` |
| GC log | `<server>/logs/orbisfox-gc.log` |

## Troubleshooting

- **"Java was not found" / "needs Java 25":** install Java 25 (for example Eclipse Temurin 25), or
  set its path in Settings.
- **The server starts, but players can't join:** check the notice at the top of the console. The
  server may need to be signed in. Also forward **UDP** port 5520 on your router.
- **"A server from an earlier OrbisFox session is still running":** OrbisFox was closed in a way
  that left the server running without its console. Press *Stop it* to take over.
- **Lots of browser windows open when OrbisFox starts:** OrbisFox opens one app-mode window using
  Chrome if you have it, otherwise Edge, with its own profile so first-run pages don't appear. If you
  prefer a normal browser tab, choose it in Settings → *Starting and stopping* → *Open OrbisFox in*.
- **OrbisFox forgot its settings, or came back as an older version:** another copy of OrbisFox
  started (an old shortcut, or a second download). From 1.3.1 on, every copy shares one data folder,
  an older copy hands over to the newest one, and OrbisFox points its shortcuts at itself. To get
  settings back from another copy, use *Restore* on the welcome screen or *Settings → OrbisFox's own
  data → Look for settings from other copies*.
- **The PC lost power, or OrbisFox was force-closed:** settings and stats are safe (see *Where things are
  kept*). A Hytale server that was running keeps running without OrbisFox; when OrbisFox opens again
  it shows *A server from an earlier OrbisFox session is still running* with a button to stop it.
  Turn on *Start the server when OrbisFox opens* and *Start OrbisFox with Windows* to come back up
  on its own after a power cut.
- **Changing config.json by hand:** stop the server first; it rewrites its settings while running.
  The World panel handles this for you: view distance and player limit change live, and the rest is
  saved and written just before the server next starts.
- **Renaming a world:** *World → Worlds →* the pencil next to a world sets the name players see
  ("AlphaFoxtrot has joined Altashioz"), also used everywhere in OrbisFox and on the map. OrbisFox
  writes it as the world's `DisplayName` while the server is stopped, so a running server picks it up
  after the next restart. The folder keeps its name (warps, player saves and `Defaults.World` point at
  it), so admin commands such as `world load` still use the folder name. Clear the name to go back.
- **The shared map (or the panel) times out on another device:** Windows Firewall is blocking it,
  often because its "Allow access?" prompt was dismissed. The map window and Settings show a warning
  with **Allow through firewall**; approve Windows' prompt on the server PC. The rule only admits
  devices on your local network.
- **The map works from other devices only with the VPN off:** from 1.3.3 OrbisFox shows the share link
  with the PC's real home-network address instead of the VPN's. If it still times out, turn on your
  VPN's *Allow LAN traffic* (or *local network sharing*) option: some VPNs block other devices at home.
- **The friends' link (Cloudflare) works only some of the time with a VPN on:** OrbisFox connects to
  Cloudflare over HTTP/2 (TCP 443) because VPNs often drop QUIC, and if the VPN keeps cloudflared from
  reaching OrbisFox on `127.0.0.1` it moves the tunnel to the PC's home-network address by itself. Both
  can be set by hand in *Settings → Friends and remote viewing → Cloudflare settings*. Running another
  Cloudflare tunnel on the same PC (EchoFox, say) is fine; OrbisFox uses its own tunnel and never stops
  another program's cloudflared.
- **`/veto` says the command doesn't exist:** the OrbisFox Bridge plugin isn't loaded. Install it
  (*Mods and logs → Install plugin*) and restart the server; plugins only load at start. Settings →
  *Operator veto* shows whether it's connected.
- **"Slow tick" lines after a backup:** saving the world can make one chunk miss its 33 ms tick
  while Java frees memory. One now and then is harmless; the watchdog only reacts to a steady stream.

## Development

```
orbisfox/          Python backend (standard library only)
  core.py          ties everything together; console parsing; scheduler
  server.py        runs the Java process: start, stop, restart, countdowns, exit code 8 updates
  hytale.py        Hytale specifics: log format, files, commands, versions
  watchdog.py      the chunk-freeze watchdog and suggestions
  jvm.py           GC log reader, finding Java
  metrics.py       CPU, memory and GPU (Windows performance counters / Linux /proc)
  veto.py          operators' /veto and the cool-down
  importer.py      reads an existing server's start script, jvm.options and config.json
  memories.py      memories from Assets.zip and the save files
  worldmap.py      the map folder, its viewer and the read-only network share
  selfupdate.py    OrbisFox updating itself from GitHub
  fsbrowse.py      the in-app folder browser and server finder
  firewall.py      checks and opens Windows Firewall for the map share and network access
  remote.py        friends viewing the map from anywhere: tunnel listener, cloudflared, friends list
  cloudflare.py    sets up the Cloudflare tunnel, DNS record and Access login through the API
  accessjwt.py     checks Cloudflare Access login tokens (RS256) on every tunnel request
  devices.py       trusted devices, sign-in codes and protected settings
  secret.py        keeps the Cloudflare tokens encrypted (Windows DPAPI)
  storage.py       the per-user data folder, power-cut-safe saves, other copies of OrbisFox
  backups.py  updates.py  players.py  bridge.py  routes.py  httpd.py  desktop.py
web/               the panel (plain HTML, CSS and ES modules; no build step)
web/livemap/       the standalone world-map viewer (copied into the map folder)
plugin/            OrbisFox Bridge, the Java server plugin
tools/mock_server.py   pretend Hytale server used by the demo and for testing
```

Run from source with `python -m orbisfox` (add `--demo` for the pretend server). The panel talks to
a JSON API under `/api/` and a Server-Sent Events stream at `/api/events`.

## Credits

- Made by AlphaFoxtrot. The UI follows the AlphaFoxtrot design system: fox orange, circuit cyan and
  hexagons on near-black teal, with a Hytale-style chamfered frame.
- The OrbisFox logo (a faceted fox over a voxel Orbis in a gold hexagon) was drawn for OrbisFox;
  its source is `assets/orbisfox.svg`.
- [Genos](https://fonts.google.com/specimen/Genos) typeface, SIL Open Font License 1.1 (`web/fonts/OFL.txt`).
- Command, log and file formats come from the official
  [Hytale Server Manual](https://support.hytale.com/hc/en-us/articles/45326769420827-Hytale-Server-Manual)
  and from how existing open-source Hytale panels and plugins use them.

OrbisFox is a fan-made tool. It is not affiliated with or endorsed by Hypixel Studios. Hytale is a
trademark of Hypixel Studios.

## License

The code and the OrbisFox logo are released under the MIT License (see [LICENSE](LICENSE)). The
AlphaFoxtrot hexagon texture (`web/img/hexgrid.jpg`) is © AlphaFoxtrot and may be used only as part of
OrbisFox.
