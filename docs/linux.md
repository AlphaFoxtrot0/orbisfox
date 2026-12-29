# OrbisFox on a Linux server

OrbisFox runs as a systemd service: it starts with the PC, needs no screen and nobody signed in, and has
its own user account with no extra rights. You use the panel from another computer.

## Installing

Needs systemd, Python 3.10 or newer, and Java 25 for the Hytale server.

```sh
git clone https://github.com/AlphaFoxtrot0/orbisfox
sudo sh orbisfox/tools/install-linux.sh
sudo orbisfox --set-password
```

| | |
|---|---|
| Program | `/opt/orbisfox` (updates itself from the panel) |
| Settings, map, stats, backups | `/var/lib/orbisfox/data` |
| Hytale server (put it here) | `/var/lib/orbisfox/server` |
| Service | `systemctl status orbisfox`, `journalctl -u orbisfox` |

The service can only write to those folders. To keep the server or backups somewhere else, run
`sudo systemctl edit orbisfox` and add `ReadWritePaths=/your/folder` under `[Service]`; the folder must
belong to the `orbisfox` user.

Turn on *Settings → Start the server when OrbisFox opens* to have the Hytale server come up with the PC.

## Opening the panel from another computer

On the other computer:

```sh
ssh -N -L 8765:127.0.0.1:8765 you@server
```

Then open `http://127.0.0.1:8765`, enter the password, and enter the code that `sudo orbisfox --device-code`
prints on the server. From then on that computer signs in by itself. For settings that decide what runs on
the server, the panel asks for a code from `sudo orbisfox --unlock`.

## Moving from a Windows PC

1. On Windows, quit OrbisFox (this stops the Hytale server), then copy the server folder and
   `%LOCALAPPDATA%\OrbisFox` to another drive. If you chose your own backup folder, copy that too.
2. Install OrbisFox on Linux as above, then stop it: `sudo systemctl stop orbisfox`.
3. Copy the server to `/var/lib/orbisfox/server` and the contents of the OrbisFox folder to
   `/var/lib/orbisfox/data`.
4. `sudo chown -R orbisfox:orbisfox /var/lib/orbisfox`, then `sudo systemctl start orbisfox`.
5. Open the panel and pick the server folder. OrbisFox clears the old `C:\` paths and lists them in its console.

Two things don't come along: the friends' map link has to be set up again (Windows encrypted its Cloudflare
tokens for that PC only; install `cloudflared` first), and the Hytale server may ask to be signed in again.

## Good to know

- *Quit* in the panel stops OrbisFox until the next boot or `sudo systemctl start orbisfox`.
- `sudo systemctl stop orbisfox` shuts the Hytale server down properly first, so it can take a while.
- Settings are readable by the `orbisfox` user only. They hold the Cloudflare tokens, which Linux has no
  built-in way to encrypt for a service.
- OrbisFox doesn't change the firewall. Players need UDP port 5520.
