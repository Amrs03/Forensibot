# ForensiBot monitor

A read-only live dashboard for the ForensiBot install on the Raspberry Pi. It is an operations add-on:
not part of the product in `forensibot/`, never imported by it, and it never writes to ForensiBot's database or talks to the model.

```
Pi:  ForensiBot (SQLite) --publisher.py--> Postgres (Neon) --monitor.py--> Angular page (live, Server-Sent Events)
```

- `web/` Angular page (Pi health tiles, alerts, runs, files of the selected run, live audit log).
- `server/monitor.py` serves the page and `/api/stream`. Reads Postgres when `MONITOR_PG_URL` is set, otherwise the Pi directly.
- `server/publisher.py` runs on the Pi and copies health, runs, audit rows and alerts into Postgres (tables `monitor_*`).
- `server/updater.py` runs on the Pi and installs every new commit on `main` (see below).
- `.env` holds `MONITOR_PG_URL=postgresql://...` (not committed; see `.env.example`).
- Needs `uv` (Python 3.12 environment) and Node.js (to build the page). The built page is not committed.

## Automatic updates

Push to `main` on GitHub and the Pi installs it within about a minute, as long as it is online. No git is needed on the Pi.

1. `updater.py` asks GitHub for the newest commit every 60 seconds.
2. It downloads that commit and copies it over `~/Forensibot`. Every file it overwrites or deletes is saved first under `~/Forensibot-backups/` (the last 15 updates are kept).
3. It reinstalls packages if a `requirements` file changed, rebuilds the page if `extras/monitor/web/` changed, and restarts the services whose code changed. It waits (up to 10 minutes) for a run that is working right now before restarting ForensiBot.
4. It checks that ForensiBot answers, then raises an alert: a panel and pop-up on every open dashboard, and a line on every terminal logged in to the Pi. A failed update raises a red alert and is not retried until the next push.

Never touched by an update: `.env` files, the Python environments, `out/` (database, reports, outbox), `team_notes/`.
Do not edit code directly on the Pi: the next update replaces it (your version goes to the backups folder).
Desktop notifications only work on `http://localhost` pages; over the local network the page shows the pop-up instead.

## Use

| What | How |
|---|---|
| Watch from this computer, any network | `./run_local.sh`, then http://localhost:8090 |
| Watch on the Pi's local network | http://<pi-address>:8080 from any device on the same Wi-Fi |
| Reach the ForensiBot page itself | `ssh pi`, then http://localhost:8000 |
| Rebuild and reinstall on the Pi | `./deploy.sh` (needs the home Wi-Fi) |

On the Pi everything runs as user services that start on boot:
`forensibot` (port 8000), `forensibot-monitor` (port 8080), `forensibot-publisher`, `forensibot-updater`.
The dashboard (8080) is open to the local network and has no password; it is read-only.
ForensiBot (8000) listens on the Pi itself only.

```
systemctl --user status forensibot forensibot-monitor forensibot-publisher forensibot-updater
systemctl --user restart forensibot      # after changing ~/Forensibot
```

The service files are in `server/`; they expect this repo at `~/Forensibot` on the Pi.

If the page says "Pi not reporting", the Pi is off or has no internet; the figures shown are its last known state.
