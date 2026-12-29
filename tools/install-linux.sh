#!/bin/sh
# Installs OrbisFox as a systemd service, running as its own user that nobody can sign in to.
#   sudo sh tools/install-linux.sh
# Run it again from a newer copy to update the program and the service; settings and worlds are kept.
set -eu

fail() { echo "$*" >&2; exit 1; }

SRC=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
APP=/opt/orbisfox
HOME_DIR=/var/lib/orbisfox

[ "$(id -u)" = 0 ] || fail "Run this with sudo."
command -v systemctl >/dev/null || fail "This needs a Linux with systemd (Debian, Ubuntu, Fedora and most others)."
[ -x /usr/bin/python3 ] || fail "Install Python first, for example: sudo apt install python3"
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || fail "OrbisFox needs Python 3.10 or newer."
[ "$SRC" != "$APP" ] || fail "Run this from a separate copy of OrbisFox, not from $APP."

if ! id orbisfox >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$HOME_DIR" --shell "$(command -v nologin || echo /bin/false)" orbisfox
fi
install -d -m 0700 -o orbisfox -g orbisfox "$HOME_DIR" "$HOME_DIR/data" "$HOME_DIR/server"
install -d -m 0755 -o orbisfox -g orbisfox "$APP"

# Program files only: not a git checkout's history, nor data kept inside the folder.
for item in orbisfox web plugin assets tools packaging docs orbisfox.pyw VERSION README.md LICENSE; do
    [ -e "$SRC/$item" ] || continue
    rm -rf "${APP:?}/$item"
    cp -R "$SRC/$item" "$APP/$item"
done
find "$APP" -name __pycache__ -type d -prune -exec rm -rf {} +
chown -R orbisfox:orbisfox "$APP"
chmod -R u=rwX,go=rX "$APP"

install -m 0644 "$SRC/packaging/orbisfox.service" /etc/systemd/system/orbisfox.service

# `sudo orbisfox --device-code` and friends, run as the right user with the right data folder.
# Python runs isolated from root's own environment.
cat > /usr/local/bin/orbisfox <<'WRAP'
#!/bin/sh
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
if [ $# = 0 ]; then
    systemctl --no-pager status orbisfox || true
    echo
    echo "sudo orbisfox --set-password | --device-code | --unlock | --devices | --revoke ID"
    exit 0
fi
cd /opt/orbisfox
exec runuser -u orbisfox -- env -i PATH=/usr/bin:/bin HOME=/var/lib/orbisfox TERM="${TERM:-dumb}" LANG="${LANG:-C.UTF-8}" \
    ORBISFOX_DATA=/var/lib/orbisfox/data ORBISFOX_SERVICE=1 /usr/bin/python3 -m orbisfox "$@"
WRAP
chmod 0755 /usr/local/bin/orbisfox

systemctl daemon-reload
if systemctl is-active --quiet orbisfox; then
    systemctl enable orbisfox
    echo "Updated. It takes effect after: sudo systemctl restart orbisfox (this stops the Hytale server first)"
else
    systemctl enable --now orbisfox
    echo "OrbisFox is running, and starts with this PC."
fi
echo "Next: put the Hytale server in $HOME_DIR/server, then run: sudo orbisfox --set-password"
