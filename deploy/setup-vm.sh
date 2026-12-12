#!/usr/bin/env bash
# Turn a fresh Debian VM into an otteur server, or bring an existing one up
# to date. Safe to re-run. Runs on the VM as root:
#
#   sudo REF=main BUCKET=gs://my-backups bash setup-vm.sh
#
# REF     git branch or tag to run (default: main)
# BUCKET  Cloud Storage bucket for nightly database backups (optional;
#         remembered after the first run)
#
# Layout:
#   /opt/otteur/app    the code (owned by root, so the service can't change it)
#   /opt/otteur/.venv  Python environment
#   /opt/otteur/.env   settings and keys (owned by otteur, mode 600)
#   /opt/otteur/data   database and outbox (owned by otteur)
set -euo pipefail

REPO="${REPO:-https://github.com/hhcauldwell/auteur.git}"
REF="${REF:-main}"
ROOT=/opt/otteur
APP="$ROOT/app"

[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
step() { echo "==> $*"; }

step "System packages and automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl git python3 python3-venv unattended-upgrades >/dev/null
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF

step "Swap file (the e2-micro has 1 GB of memory)"
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
    [ -f /swapfile ] || { fallocate -l 2G /swapfile; chmod 600 /swapfile; mkswap -q /swapfile; }
    swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab

step "otteur user and directories"
id otteur >/dev/null 2>&1 || useradd --system --home-dir "$ROOT" --no-create-home --shell /usr/sbin/nologin otteur
install -d -o root -g root -m 755 "$ROOT"
install -d -o otteur -g otteur -m 750 "$ROOT/data"

step "Code: $REF"
if [ -d "$APP/.git" ]; then
    git -C "$APP" fetch -q --tags origin
else
    git clone -q "$REPO" "$APP"
fi
if git -C "$APP" rev-parse -q --verify "origin/$REF" >/dev/null; then
    git -C "$APP" checkout -q --detach "origin/$REF"
else
    git -C "$APP" checkout -q --detach "$REF"
fi
echo "    now at $(git -C "$APP" log -1 --format='%h %s')"

step "Python environment"
[ -x "$ROOT/.venv/bin/python" ] || python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/pip" install -q --upgrade pip
"$ROOT/.venv/bin/pip" install -q "$APP"

step "systemd services"
install -m 644 "$APP"/deploy/systemd/*.service "$APP"/deploy/systemd/*.timer /etc/systemd/system/
install -m 755 "$APP/deploy/backup.sh" /usr/local/bin/otteur-backup
if [ -n "${BUCKET:-}" ]; then
    echo "BUCKET=$BUCKET" > /etc/default/otteur-backup
fi
systemctl daemon-reload

if [ ! -f "$ROOT/.env" ]; then
    echo
    echo "Almost done: no $ROOT/.env yet. Copy your settings and database up"
    echo "(deploy/copy-data.sh on your laptop), then run this script again."
    exit 0
fi
chown otteur:otteur "$ROOT/.env"
chmod 600 "$ROOT/.env"

step "Starting"
systemctl enable -q otteur-web.service otteur-run.timer
systemctl restart otteur-web.service
systemctl start otteur-run.timer
if [ -f /etc/default/otteur-backup ]; then
    systemctl enable -q --now otteur-backup.timer
else
    echo "    (no BUCKET given: nightly backups are off)"
fi

sleep 3
if curl -fsS http://127.0.0.1:8000/health >/dev/null; then
    echo "    web app is up"
else
    echo "    web app did not respond; see: journalctl -u otteur-web -n 50" >&2
    exit 1
fi
systemctl list-timers 'otteur-*' --no-pager
