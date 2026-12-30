#!/usr/bin/env bash
# Build the dashboard and install it on the Pi (inside its ForensiBot folder). Needs the home Wi-Fi.
# Usage: ./deploy.sh [ssh-host]      default: the "pi" entry in ~/.ssh/config
set -euo pipefail
cd "$(dirname "$0")"
HOST=${1:-pi}
DEST=Forensibot/extras/monitor
(cd web && NG_CLI_ANALYTICS=false npx ng build)
ssh "$HOST" "mkdir -p ~/$DEST ~/.config/systemd/user"
rsync -a --delete --exclude .env --exclude .venv --exclude state --exclude node_modules --exclude .angular --exclude __pycache__ ./ "$HOST":$DEST/
rsync -a server/forensibot-monitor.service server/forensibot-publisher.service server/forensibot-updater.service "$HOST":.config/systemd/user/
ssh "$HOST" "set -e; export PATH=\$HOME/.local/bin:\$PATH; cd ~/$DEST
[ -f .env ] || { echo 'Missing .env on the Pi (copy .env.example and fill in MONITOR_PG_URL)'; exit 1; }
[ -d .venv ] || uv venv --python 3.12 .venv >/dev/null 2>&1
uv pip install --quiet --python .venv/bin/python -r requirements.txt
systemctl --user daemon-reload
systemctl --user enable forensibot-monitor.service forensibot-publisher.service forensibot-updater.service >/dev/null 2>&1
systemctl --user restart forensibot-monitor.service forensibot-publisher.service forensibot-updater.service
sleep 4; systemctl --user is-active forensibot-monitor.service forensibot-publisher.service forensibot-updater.service"
