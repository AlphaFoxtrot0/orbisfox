# The world map: explored area, streaming and sharing

## How it's made, and why it doesn't slow the server down

Hytale already draws a map image for every chunk near a player, for the in-game map. The OrbisFox
Bridge plugin **copies those finished images** on a low-priority thread every 30 seconds. It doesn't
ask the server to render anything extra, and it never loads or generates terrain to draw the map. It
stitches the images into region tiles (16 × 16 chunks, 512 × 512 blocks) at three zoom levels and saves
them as small PNG files in OrbisFox's map folder (`data/map` by default).

The map you see is **drawn by your browser**, from those files. The server PC just hands files out,
which is about the cheapest thing a computer can do. Open it on another PC or in OBS and that PC does
the drawing.

The map covers everywhere players have been since the plugin was installed. To fill in areas explored
earlier, turn on *Settings → World map → Fill in areas explored before OrbisFox*. It works through those
old chunks a dozen at a time, and **only while nobody is online**, because the server has to load them
to draw them.

## Viewing it

- **In OrbisFox:** the map button on the right rail. Tick *Loaded chunks* to see which chunks are in the
  server's memory right now, a quick way to spot players spread out across the world.
- **In a browser on the server PC:** *Open in browser* in the map window, which opens a link with a private key in it.

## Memories

The same site has a **Memories** tab next to *Map*: how many creature memories the server has restored,
every memory nobody has found yet with the zones, biomes and time of day the creature appears, and which
players are carrying memories they haven't restored yet. It is read from the game's own files every
couple of minutes (after the server saves), so it needs no plugin and costs the server nothing.

Link straight to it with `?view=memories`, and pick the list with `&filter=missing`, `carried`,
`restored` or `all`. With `overlay=1` the search box and footnote are hidden, which makes a tidy
"memories left to find" panel for a stream.

Turn the page off, or hide carriers' names, in *Settings → World map*.

## On another PC, a phone, or your stream

1. *Settings → World map → Share the map on my network*, then **Save**.
2. Copy the link from the map window (*Copy share link*). It looks like `http://192.168.1.20:8767/`.

The share runs on its own port and serves **only** the map: no panel, no controls, no console. You can
set a *Map key*; viewers then need `?key=...` in the link (the copied link includes it).

### OBS

Add a **Browser** source with the share link, plus options after `?` (join them with `&`):

| Option | What it does |
|---|---|
| `overlay=1` | hides every button and label, just the map |
| `bg=transparent` | transparent outside the explored land, for layering over your scene |
| `follow=PlayerName` | keeps that player in the middle |
| `x=100&z=-250&zoom=0.5` | starting position (blocks) and zoom (screen pixels per block) |
| `players=0` | hides player markers (to stop stream snipers seeing where you are) |
| `world=name` | a specific world |
| `refresh=120` | look for new tiles every 120 seconds (default 60) |
| `view=memories` | open the Memories tab instead of the map |
| `filter=missing` | which memories to list: `missing`, `carried`, `restored` or `all` |

Example: `http://192.168.1.20:8767/?overlay=1&follow=Trey&zoom=0.8`

Player positions update every 10 seconds. Turn them off entirely in *Settings → World map → Show
players on the map*.

### Friends anywhere, with a login (Cloudflare)

*Settings → Friends and remote viewing* puts the map at your own address, for example
`https://hytale.example.com/map`, for the people on a list you keep in OrbisFox. Friends type their
email, Cloudflare emails them a code, and they're in. Everyone else gets Cloudflare's sign-in page.

What you need: a domain whose DNS is in Cloudflare, Cloudflare **Zero Trust** turned on once (a team
name and the Free plan), and an API token. OrbisFox shows the exact token permissions. Press *Set up*
and OrbisFox creates everything in your Cloudflare account:

| In Cloudflare | What it does |
|---|---|
| Tunnel "OrbisFox" | `cloudflared` on the server PC connects out to Cloudflare. No router ports, no firewall rules, your home address stays private. OrbisFox downloads and runs `cloudflared` itself. |
| DNS record for your address | Points it at the tunnel. OrbisFox never replaces a record that's already there. |
| Access policy "OrbisFox friends" | Allows exactly the emails on your list. OrbisFox rewrites it whenever you add or remove someone. |
| Access application "OrbisFox map" | Puts the login in front of your address. It's created before the address goes live. |
| One-time PIN login | Codes by email. Add Google or others in Cloudflare if you like; they appear automatically. |

Two locks: Cloudflare checks the login, and OrbisFox checks Cloudflare's signed login token again on
every request, along with whether that email is still on your list. So removing a friend works at
once (Cloudflare also signs them out), and a deleted or misconfigured Access application can't open
the map to everyone. The tunnel only reaches a listener that answers on the server PC itself, which
serves the map and Memories and nothing else. The panel and console are never reachable this way.

The API token is stored encrypted with Windows' own protection (only your Windows account on that PC
can read it). *Cloudflare settings → Remove from Cloudflare* deletes everything OrbisFox created.

**OBS:** on a computer that has the panel open, press *Settings → World map → Copy OBS link* (no sign-in; the
link has a private key in it, and *New link* replaces it). Links from before 1.4 without the key no longer
work. On another PC, add the friends link as a Browser source, right-click it, choose *Interact* and sign in once. The
sign-in lasts as long as you set (up to 30 days).

### Other ways

- **Upload the folder.** The map folder is a complete static website (`index.html`, the viewer, tiles
  and JSON). Copy it to GitHub Pages, Cloudflare Pages, Netlify or any web host. It shows the map as of
  when you copied it; player positions only work on the live share.
- Don't forward the map port on your router: the network share has no per-person login.

## Files in the map folder

```
index.html, livemap.js, livemap.css, fonts/, img/   the viewer (copied in by OrbisFox)
worlds.json                                        worlds that have tiles
players.json, status.json                          live extras, rewritten every 10 s
memories.json                                      the Memories tab (only rewritten when it changes)
<world>/index.json                                 list of region tiles
<world>/1/<rx>_<rz>.png                            full detail (1 pixel per block)
<world>/4/<rx>_<rz>.png, <world>/16/...            zoomed-out versions
<world>/captured.bin                               which chunks are already drawn (plugin bookkeeping)
```
